"""A Git repository, read through the user's `git`: every branch, tag and commit, with Git LFS and git-annex content
taken from the local stores. No hook runs, nothing is checked out and nothing is written."""
from __future__ import annotations

import contextlib
import io
import os
import re
import shutil
import subprocess
import threading
from collections import OrderedDict
from collections.abc import Iterator
from pathlib import Path
from typing import Any, BinaryIO, ClassVar

from av_plugin_sdk.base import Source
from av_plugin_sdk.context import Context
from av_plugin_sdk.errors import Damaged, NotFound, Unsupported
from av_plugin_sdk.mapping import Field
from av_plugin_sdk.types import Detection, FileItem, Identity, Inspection, Revision, Scope, Warn

from . import gitannex

LFS_MAGIC = b"version https://git-lfs.github.com/spec/v1"
_LFS_MAGICS = (LFS_MAGIC, b"version https://hawser.github.com/spec/v1")  # the old name, which Git LFS still reads
_LFS = re.compile(rb"oid sha256:([0-9a-f]{64})\nsize (\d+)")
_FIELDS = "%x00".join(("%H", "%P", "%an", "%ae", "%aI", "%cn", "%ce", "%cI", "%N", "%B"))
_POINTER_LIMIT = 1024


class _Pipe(io.RawIOBase):
    """The output of `git cat-file` as a file; a failure of git is an error, never a short file."""

    def __init__(self, process: subprocess.Popen[bytes]) -> None:
        self.process = process

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: Any) -> int:
        assert self.process.stdout is not None
        data = self.process.stdout.read(len(buffer))
        if not data and self.process.wait() != 0:
            raise Damaged("git could not read an object of the repository")
        buffer[:len(data)] = data
        return len(data)

    def close(self) -> None:
        if not self.closed:
            assert self.process.stdout is not None
            self.process.stdout.close()
            self.process.kill()
            self.process.wait()
        super().close()


class _CatFile:
    """One `git cat-file` process that answers one object after the other; starting git per object is far slower."""

    def __init__(self, command: list[str], env: dict[str, str]) -> None:
        self.lock = threading.Lock()
        self.process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL, env=env)

    def ask(self, identifier: str, content: bool) -> tuple[str, int, bytes]:
        """`(type, size, content)`; `content` is for a `--batch` process, not for `--batch-check`."""
        assert self.process.stdin is not None and self.process.stdout is not None
        with self.lock:
            try:
                self.process.stdin.write(identifier.encode() + b"\n")
                self.process.stdin.flush()
            except OSError as exc:  # git has already ended: a broken pipe, on Windows an invalid argument
                raise Damaged("git could not read an object of the repository") from exc
            header = self.process.stdout.readline().split()
            if len(header) != 3:
                raise Damaged(f"the object {identifier} is missing", next_step="Check the repository with `git fsck`.")
            size = int(header[2])
            data = self.process.stdout.read(size + 1)[:-1] if content else b""
            if content and len(data) != size:
                raise Damaged("git could not read an object of the repository")
            return header[1].decode(), size, data

    def close(self) -> None:
        self.process.kill()
        self.process.wait()
        for stream in (self.process.stdin, self.process.stdout):
            with contextlib.suppress(OSError):
                if stream:
                    stream.close()


#: larger files are streamed by a git process of their own
_IN_MEMORY = 4 << 20
#: folder entries kept in memory (the newest used folders): a long history has millions
_KEPT_ENTRIES = 200_000


class GitSource(Source):
    """Git repositories with their history, Git LFS files and git-annex content."""

    VERSION = "1.0.0"
    LEVEL = 3
    TESTED = "real"
    SUMMARY = "Git, with Git LFS, git-annex and DataLad"
    CHECKED_AGAINST = ("https://github.com/git-lfs/git-lfs/blob/main/docs/spec.md", "2026-12-29")
    MAPPING: ClassVar[tuple[Field, ...]] = (
        Field("commit", "commit"), Field("parents", "parents"), Field("author", "author"),
        Field("author time", "timestamp"), Field("message", "message"), Field("branch", "branch"), Field("tag", "tag"),
        Field("committer", "imported_from.committer", "source-metadata"),
        Field("commit id", "imported_from.revision", "source-metadata"),
        Field("notes", "imported_from.extra.notes", "source-metadata"),
        Field("signature", "imported_from.extra.signature", "source-metadata"),
        Field("executable bit", "imported_from.extra.modes", "source-metadata"),
        Field("annotated tag message", "imported_from.extra.tag_messages", "source-metadata"),
        Field("LFS pointer", "file", "lossy", "the real bytes are stored; the pointer's hash is checked"),
        Field("submodule", "reference file", "lossy", "its address and commit are kept, not its content"),
        Field("git-annex files", "file", "lossy", "the real bytes; without them the key and a known address are kept"),
        Field("symbolic link", kind="not-mapped"), Field("hooks and local settings", kind="not-mapped"),
    )

    root: Path | None = None
    git_dir: Path
    annex: gitannex.Annex

    def __init__(self, context: Context | None = None) -> None:
        super().__init__(context)
        self._readers: dict[str, _CatFile] = {}
        self._forget()

    def _forget(self) -> None:
        """What was learned about objects of the repository that was open before."""
        for reader in self._readers.values():
            reader.close()
        self._readers = {}
        self._trees: OrderedDict[str, list[tuple[str, str, str]]] = OrderedDict()
        self._kept = 0
        self._sizes: dict[str, int] = {}
        self._special: dict[tuple[str, bool], tuple[tuple[str, int] | None, str | None]] = {}

    def close(self) -> None:
        self._forget()

    def _reader(self, form: str) -> _CatFile:
        if form not in self._readers:
            self._readers[form] = _CatFile(self._command("cat-file", form), self._env())
        return self._readers[form]

    def _size(self, identifier: str) -> int:
        if identifier not in self._sizes:
            self._sizes[identifier] = self._reader("--batch-check").ask(identifier, False)[1]
        return self._sizes[identifier]

    def _tree(self, identifier: str) -> list[tuple[str, str, str]]:
        """`(mode, name, id)` of one folder, in Git's order. Unchanged folders are read once for all revisions."""
        if identifier in self._trees:
            self._trees.move_to_end(identifier)
        else:
            kind, _size, data = self._reader("--batch").ask(identifier, True)
            if kind != "tree":
                raise Damaged(f"the object {identifier} is not a folder", next_step="Check the repository with `git fsck`.")
            width, at, found = len(identifier) // 2, 0, []
            while at < len(data):
                end = data.index(b"\0", at)
                mode, _, name = data[at:end].partition(b" ")
                found.append((mode.decode(), name.decode("utf-8", "surrogateescape"),
                              data[end + 1:end + 1 + width].hex()))
                at = end + 1 + width
            self._trees[identifier] = found
            self._kept += len(found)
            while self._kept > _KEPT_ENTRIES and len(self._trees) > 1:
                self._kept -= len(self._trees.popitem(last=False)[1])
        return self._trees[identifier]

    def _entries(self, identifier: str, prefix: str = "") -> Iterator[tuple[str, str, str]]:
        """`(mode, id, path)` of every file and submodule below a folder, as `git ls-tree -r` lists them."""
        for mode, name, child in self._tree(identifier):
            if mode == "40000":
                yield from self._entries(child, f"{prefix}{name}/")
            else:
                yield mode, child, prefix + name

    # -- running git ------------------------------------------------------------------------------------------------

    def _command(self, *args: str) -> list[str]:
        if not shutil.which("git"):
            raise Unsupported("git is not installed", next_step="Install Git, then run the command again.")
        return ["git", "-C", str(self.root), "-c", f"core.hooksPath={os.devnull}", "-c", "core.quotepath=off",
                "-c", "log.showSignature=false", "--no-replace-objects", *args]

    def _env(self) -> dict[str, str]:
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        return {**env, "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0"}

    def _git(self, *args: str, stdin: bytes | None = None) -> bytes:
        done = subprocess.run(self._command(*args), input=stdin, capture_output=True, env=self._env(), check=False)
        if done.returncode != 0:
            last = done.stderr.decode("utf-8", "replace").strip().splitlines()[-1:]
            raise Damaged(f"git {args[0]} failed: {' '.join(last)}", next_step="Check the repository with `git fsck`.")
        return done.stdout

    def _batch(self, ids: list[str]) -> Iterator[tuple[str, str, bytes]]:
        """`(id, type, content)` of each object."""
        out = io.BytesIO(self._git("cat-file", "--batch", stdin="".join(f"{i}\n" for i in ids).encode()))
        for wanted in ids:
            header = out.readline().split()
            if len(header) != 3:
                raise Damaged(f"the object {wanted} is missing", next_step="Check the repository with `git fsck`.")
            content = out.read(int(header[2]))
            out.read(1)
            yield wanted, header[1].decode(), content

    # -- the contract -----------------------------------------------------------------------------------------------

    def _open_repository(self, location: str) -> bool:
        path = Path(location)
        if not path.is_dir() or not shutil.which("git"):
            return False
        bare = (path / "HEAD").is_file() and (path / "objects").is_dir()
        if not (path / ".git").exists() and not bare:
            return False
        self.root = path.resolve()
        done = subprocess.run(self._command("rev-parse", "--git-common-dir"), capture_output=True, env=self._env(), check=False)
        if done.returncode != 0:
            return False
        found = Path(done.stdout.decode("utf-8", "surrogateescape").strip())
        self.git_dir = found if found.is_absolute() else self.root / found
        self._forget()
        self.annex = gitannex.Annex(self.git_dir, self._git)
        return True

    def detect(self, location: str) -> Detection | None:
        if not self._open_repository(location):
            return None
        return Detection("git", str(self.root), details={"lfs": (self.git_dir / "lfs").is_dir()})

    def _refs(self) -> dict[str, list[str]]:
        """Commit id -> names, `heads/x` and `tags/y`. Annotated tags count for the commit they lead to."""
        found: dict[str, list[str]] = {}
        out = self._git("for-each-ref", "--format=%(refname)%00%(objecttype)%00%(objectname)%00%(*objecttype)%00%(*objectname)",
                        "refs/heads", "refs/tags")
        for line in out.decode("utf-8", "surrogateescape").splitlines():
            name, kind, identifier, deref_kind, deref = line.split("\0")
            if kind == "tag":
                kind, identifier = deref_kind, deref
            if kind == "commit":
                found.setdefault(identifier, []).append(name[len("refs/"):])
        return found

    def inspect(self, location: str, scope: Scope) -> Inspection:
        if not self._open_repository(location):
            raise NotFound(f"{location} is not a Git repository")
        refs = self._refs()
        count = int(self._git("rev-list", "--count", "--branches", "--tags").strip() or 0)
        warnings: list[Warn] = []
        if (self.git_dir / "shallow").is_file():
            warnings.append(Warn("shallow", "the repository is shallow: older commits are not there"))
        files: set[str] = set()
        total = 0
        for tip in refs:
            for item in self.files(tip):
                files.add(item.path)
                if item.key.startswith("annex:"):
                    if item.reference:
                        warnings.append(Warn("annex-missing", "annexed content is not here; `git annex get` gets it", item.path))
                elif item.reference:
                    warnings.append(Warn("submodule", "a submodule is referenced, not copied", item.path))
                elif item.key.startswith("lfs:") and not self._lfs_file(item.key[4:]).is_file():
                    warnings.append(Warn("lfs-missing", "LFS content is not here; `git lfs fetch --all` gets it", item.path))
        total += sum(self._unique_blobs())
        names = tuple(sorted({name for group in refs.values() for name in group}))
        unique = dict.fromkeys((w.code, w.item) for w in warnings)
        first = {(w.code, w.item): w for w in reversed(warnings)}
        return Inspection("git", str(self.root), version=self._git("version").decode().split()[-1], refs=names,
                          revisions=count, files=len(files), bytes=total, warnings=tuple(first[key] for key in unique))

    def _unique_blobs(self) -> Iterator[int]:
        listed = self._git("rev-list", "--objects", "--branches", "--tags").split(b"\n")
        ids = b"".join(line.split(b" ", 1)[0] + b"\n" for line in listed if line)
        for line in self._git("cat-file", "--batch-check=%(objecttype) %(objectsize)", stdin=ids).splitlines():
            kind, _, size = line.partition(b" ")
            if kind == b"blob":
                yield int(size)

    def revisions(self, scope: Scope, after: str | None = None) -> Iterator[Revision]:
        refs = self._refs()
        if not refs:
            return
        args = ["log", "-z", "--topo-order", "--reverse", "--branches", "--tags", f"--format={_FIELDS}"]
        if scope.since:
            args.append(f"--since={scope.since}")
        fields = self._git(*args).decode("utf-8", "replace").split("\0")
        rows = [fields[i:i + 10] for i in range(0, len(fields) - 9, 10)]
        signatures = {}
        for identifier, _, content in self._batch([row[0] for row in rows]):
            header = content.split(b"\n\n", 1)[0]
            found = re.search(rb"\ngpgsig(?:-sha256)? (.*(?:\n .*)*)", header)
            if found:
                signatures[identifier] = found.group(1).replace(b"\n ", b"\n").decode("ascii", "replace")
        known = {row[0] for row in rows}
        waiting = after is not None
        for commit, parents, name, email, time, c_name, c_email, c_time, notes, message in rows:
            if waiting:
                waiting = commit != after
                continue
            extra: dict[str, Any] = {"committed": c_time}
            if notes.strip():
                extra["notes"] = notes.rstrip("\n")
            if commit in signatures:
                extra["signature"] = signatures[commit]
            yield Revision(commit, tuple(p for p in parents.split() if p in known), Identity(name, email),
                           Identity(c_name, c_email), time, message.rstrip("\n"), tuple(sorted(refs.get(commit, []))), extra)

    def _look_inside(self, identifier: str, link: bool) -> tuple[tuple[str, int] | None, str | None]:
        """A small file may stand for another one: `(LFS pointer, git-annex key)`."""
        if (identifier, link) not in self._special:
            size = self._size(identifier)
            pointer, key = None, None
            if size <= _POINTER_LIMIT and (link or min(map(len, _LFS_MAGICS)) < size):
                content = self._reader("--batch").ask(identifier, True)[2]
                found = _LFS.search(content) if content.startswith(_LFS_MAGICS) else None
                pointer = (found.group(1).decode(), int(found.group(2))) if found else None
                key = gitannex.key_of(content, link)
            self._special[(identifier, link)] = (pointer, key)
        return self._special[(identifier, link)]

    def files(self, revision: str) -> Iterator[FileItem]:
        commit = self._reader("--batch").ask(revision, True)[2]
        for mode, identifier, path in self._entries(commit.split(b"\n", 1)[0].split()[1].decode()):
            executable = "exec" if mode == "100755" else ""
            if mode == "160000":
                yield FileItem(path, 0, key=f"submodule:{identifier}",
                               reference=self._submodule(revision, path, identifier))
                continue
            pointer, key = self._look_inside(identifier, mode == "120000")
            if key:
                yield self._annexed(path, key, executable)
            elif mode == "120000":
                continue
            elif pointer:
                yield FileItem(path, pointer[1], {"sha256": pointer[0]}, key=f"lfs:{pointer[0]}", mode=executable)
            else:
                yield FileItem(path, self._size(identifier), {"git-blob": identifier}, key=f"git:{identifier}",
                               mode=executable)

    def _annexed(self, path: str, key: str, mode: str) -> FileItem:
        hashes, size = gitannex.facts(key)
        found = self.annex.find(key)
        if found:
            return FileItem(path, found.stat().st_size, hashes, key=f"annex:{key}", mode=mode)
        return FileItem(path, size, hashes, key=f"annex:{key}", mode=mode,
                        reference=self.annex.address(key) or f"git-annex:{key}")

    def _submodule(self, revision: str, path: str, commit: str) -> str:
        done = subprocess.run(self._command("config", f"--blob={revision}:.gitmodules", "--get-regexp", r"\.(path|url)$"),
                              capture_output=True, env=self._env(), check=False)
        values = dict(line.split(" ", 1) for line in done.stdout.decode("utf-8", "replace").splitlines() if " " in line)
        for key, value in values.items():
            if key.endswith(".path") and value == path:
                return f"git+{values.get(key[:-5] + '.url', '')}@{commit}"
        return f"git+@{commit}"

    def _lfs_file(self, oid: str) -> Path:
        return self.git_dir / "lfs" / "objects" / oid[:2] / oid[2:4] / oid

    def open(self, item: FileItem, offset: int = 0) -> BinaryIO:
        kind, _, identifier = item.key.partition(":")
        if kind == "lfs":
            path = self._lfs_file(identifier)
            if not path.is_file():
                raise NotFound(f"the LFS content of {item.path} is not in the repository",
                               next_step="Run `git lfs fetch --all` there, then `av migrate resume`.")
            handle = open(path, "rb")
            handle.seek(offset)
            return handle
        if kind == "annex":
            content = self.annex.find(identifier)
            if content is None:
                raise NotFound(f"the annexed content of {item.path} is not in the repository",
                               next_step="Run `git annex get --all` there, then `av migrate resume`.")
            handle = open(content, "rb")
            handle.seek(offset)
            return handle
        if kind != "git":
            raise Unsupported(f"{item.path} is only referenced")
        if self._size(identifier) <= _IN_MEMORY:
            data = io.BytesIO(self._reader("--batch").ask(identifier, True)[2])
            data.seek(offset)
            return data
        process = subprocess.Popen(self._command("cat-file", "blob", identifier), stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL, env=self._env())
        stream = io.BufferedReader(_Pipe(process))
        left = offset
        while left:
            skipped = stream.read(min(left, 1 << 20))
            if not skipped:
                break
            left -= len(skipped)
        return stream
