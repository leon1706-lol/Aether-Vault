"""Writes a repository out again: its history into Git (large files as Git LFS, or data as DVC pointers), or one
version as plain files. Other destinations are in `export_remote`. The repository is only read."""
from __future__ import annotations

import datetime as _dt
import fnmatch
import json
import re
import shutil
import subprocess
import tempfile
from collections.abc import Iterable
from pathlib import Path
from typing import Any, BinaryIO

from av_engine import pathsafe
from av_engine import refs
from av_engine import sync
from av_areas.runs.service import cards
from av_engine import objects
from av_integrations.rules.history import order_revisions

from ..core import transfer
from ..core.yamlfile import load_yaml

from .engine import RECORD_BRANCH
from .state import MigrationError

LFS_POINTER = "version https://git-lfs.github.com/spec/v1\noid sha256:{}\nsize {}\n"
#: what each destination has no place for
NOT_CARRIED = {
    "git": ("metrics", "labels on commits", "runs", "comments, reviews and permissions"),
    "dvc": ("metrics", "labels on commits", "runs", "pipeline stages", "comments, reviews and permissions"),
    "filesystem": ("history", "other branches and tags", "authors and messages", "metrics", "runs",
                   "comments, reviews and permissions"),
}
_IDENTITY = re.compile(r"\s*([^<>]*?)\s*<([^<>]*)>\s*\Z")
_SCRATCH = "refs/av-export/import"
#: files the plain export adds itself
MANIFEST, SUMS = "av-export.json", "SHA256SUMS"
#: kinds written into a folder on this computer
LOCAL = ("git", "dvc", "filesystem")
#: a DVC export gives these to DVC, as it does anything from `DVC_FROM` bytes on
DATA_SUFFIXES = frozenset(cards.MODEL_EXTS + cards.DATA_EXTS)
DVC_FROM = 1024 * 1024


def _load(repo_root: Path, commit: str) -> dict[str, Any]:
    found = sync.load_local_commit(repo_root, commit)
    if found is None:
        raise MigrationError(f"commit {commit[:12]} is not here; fetch the whole history first (`av fetch --all`)")
    return found


def history(repo_root: Path) -> tuple[list[str], dict[str, dict[str, Any]], dict[str, str], dict[str, str]]:
    """(commits, parents first; their data; branch -> tip; tag -> commit)."""
    branches = {name: tip for name, tip in refs.list_branches(repo_root).items() if tip}
    tags = {name: (refs.read_tag(repo_root, name) or {})["target"] for name in refs.tag_names(repo_root)}
    commits: dict[str, dict[str, Any]] = {}
    waiting = [*branches.values(), *tags.values()]
    while waiting:
        commit = waiting.pop()
        if commit not in commits:
            commits[commit] = _load(repo_root, commit)
            waiting += commits[commit].get("parents") or []
    order, why = order_revisions([(c, commits[c].get("parents") or []) for c in sorted(commits)])
    if why:
        raise MigrationError(f"the history cannot be ordered: {why}")
    return order, commits, branches, tags


def _empty(dest: Path, overwrite: bool) -> None:
    if dest.exists() and not dest.is_dir():
        raise MigrationError(f"{dest} is a file")
    if dest.is_dir() and any(dest.iterdir()) and not overwrite:
        raise MigrationError(f"{dest} is not empty; use --overwrite to write into it")


def check(kind: str, repo_root: Path, dest: Path, *, overwrite: bool = False) -> dict[str, Any]:
    """What would be written and what cannot be carried over, without writing anything."""
    if kind not in LOCAL:
        raise MigrationError(f"an export into a folder is {', '.join(LOCAL)}, not '{kind}'")
    _empty(dest, overwrite)
    if dest.resolve() == repo_root.resolve() or (repo_root / ".av").resolve() in [dest.resolve(), *dest.resolve().parents]:
        raise MigrationError("an export cannot be written over the repository it reads")
    order, _commits, branches, tags = history(repo_root)
    if not order:
        raise MigrationError("there is no commit to export")
    every = kind != "filesystem"
    return {"to": kind, "destination": str(dest), "commits": len(order) if every else 1,
            "branches": sorted(branches) if every else [], "tags": sorted(tags) if every else [],
            "not_carried": list(NOT_CARRIED[kind])}


def to_filesystem(repo_root: Path, dest: Path, *, ref: str = "HEAD", overwrite: bool = False) -> dict[str, Any]:
    """One version as plain files, with a list of them and their SHA-256."""
    summary = check("filesystem", repo_root, dest, overwrite=overwrite)
    commit = refs.resolve_rev(repo_root, ref)
    tree = _load(repo_root, commit)["tree"]
    pathsafe.validate_tree_paths(tree)
    clash = sorted({MANIFEST, SUMS} & set(tree))
    if clash:
        raise MigrationError(f"the version holds a file named {clash[0]}, which the export writes itself")
    dest.mkdir(parents=True, exist_ok=True)
    files = []
    for path in sorted(tree):
        objects.read_committed_to_temp(repo_root, path, tree[path], dest)
        files.append({"path": path, "size": tree[path].get("size", 0), "sha256": tree[path]["hash"]})
    record = {"export_version": 1, "commit": commit, "files": files}
    (dest / MANIFEST).write_bytes((json.dumps(record, indent=1) + "\n").encode())
    (dest / SUMS).write_bytes("".join(f"{f['sha256']}  {f['path']}\n" for f in files).encode())
    return {**summary, "commit": commit, "files": len(files), "bytes": sum(f["size"] for f in files)}


def _git(dest: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(dest), "-c", f"core.hooksPath={dest / '.git' / 'no-hooks'}", *args],
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    if done.returncode:
        raise MigrationError(f"git {args[0]} failed: {done.stderr.strip()[-300:]}")
    return done.stdout


def _person(value: Any, time: str) -> bytes:
    if isinstance(value, dict):
        value = f"{value.get('name', '')} <{value.get('email', '')}>"
    text = str(value or "unknown").replace("\n", " ")
    match = _IDENTITY.match(text)
    name, email = (match[1], match[2]) if match else (re.sub("[<>]", "", text).strip(), "")
    when = _dt.datetime.fromisoformat(time.replace("Z", "+00:00"))
    if when.tzinfo is None:
        when = when.replace(tzinfo=_dt.timezone.utc)
    return f"{name or 'unknown'} <{email}> {int(when.timestamp())} +0000".encode()


def _quoted(path: str) -> bytes:
    escaped = path.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
    return f'"{escaped}"'.encode()


def _lfs_patterns(attributes: bytes) -> list[str]:
    found = []
    for line in attributes.decode("utf-8", "replace").splitlines():
        parts = line.split()
        if len(parts) > 1 and not parts[0].startswith("#") and "filter=lfs" in parts[1:]:
            found.append(parts[0])
    return found


def _tracked(path: str, patterns: Iterable[str]) -> bool:
    name = path.rsplit("/", 1)[-1]
    return any(fnmatch.fnmatchcase(path if "/" in pattern else name,
                                   pattern.lstrip("/").replace("[[:space:]]", " ")) for pattern in patterns)


class _Stream:
    """The input of `git fast-import`; a blob is sent once, however many commits hold it."""

    def __init__(self, repo_root: Path, dest: Path, out: BinaryIO, scratch: Path, lfs_from: int,
                 dvc: bool = False) -> None:
        self.repo_root, self.out, self.scratch, self.lfs_from = repo_root, out, scratch, lfs_from
        self.cache = dest / ".dvc" / "cache" / "files" / "md5" if dvc else None
        self.pointers: dict[tuple[str, str], int] = {}
        self.data_files: set[str] = set()
        self.store = dest / ".git" / "lfs" / "objects"
        self.blobs: dict[tuple[str, bool], int] = {}
        self.large: set[str] = set()
        self.ref = _SCRATCH  # where the commits are made before the real branches are set
        self.marks = 0

    def mark(self) -> int:
        self.marks += 1
        return self.marks

    def data(self, content: bytes) -> None:
        self.out.write(b"data %d\n" % len(content) + content + b"\n")

    def made_blob(self, content: bytes) -> int:
        mark = self.mark()
        self.out.write(b"blob\nmark :%d\n" % mark)
        self.data(content)
        return mark

    def read(self, path: str, entry: dict[str, Any]) -> Path:
        return objects.read_committed_to_temp(self.repo_root, path, entry, self.scratch)

    def blob(self, path: str, entry: dict[str, Any], as_lfs: bool) -> int:
        key = (entry["hash"], as_lfs)
        if key not in self.blobs:
            found = self.read(path, entry)
            if as_lfs:
                oid = entry["hash"]
                target = self.store / oid[:2] / oid[2:4] / oid
                target.parent.mkdir(parents=True, exist_ok=True)
                size = found.stat().st_size
                shutil.move(str(found), str(target))
                self.blobs[key] = self.made_blob(LFS_POINTER.format(oid, size).encode())
                self.large.add(oid)
            else:
                mark = self.mark()
                self.out.write(b"blob\nmark :%d\ndata %d\n" % (mark, found.stat().st_size))
                with open(found, "rb") as handle:
                    shutil.copyfileobj(handle, self.out, 1 << 20)
                self.out.write(b"\n")
                found.unlink()
                self.blobs[key] = mark
        return self.blobs[key]

    def pointer(self, path: str, entry: dict[str, Any]) -> int:
        """The blob of `<path>.dvc`; the data goes into the cache under its MD5."""
        assert self.cache is not None
        name = path.rsplit("/", 1)[-1]
        key = (entry["hash"], name)
        if key not in self.pointers:
            found = self.read(path, entry)
            with open(found, "rb") as handle:
                md5 = transfer.stream_digest(handle, "md5")
            size = found.stat().st_size
            target = self.cache / md5[:2] / md5[2:]
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(found), str(target))
            self.data_files.add(md5)
            text = f"outs:\n- md5: {md5}\n  size: {size}\n  hash: md5\n  path: {json.dumps(name)}\n"
            self.pointers[key] = self.made_blob(text.encode())
        return self.pointers[key]

    def _text(self, path: str, tree: dict[str, Any]) -> bytes:
        found = self.read(path, tree[path])
        content = found.read_bytes()
        found.unlink()
        return content

    def _with_dvc(self, tree: dict[str, Any]) -> list[tuple[int, str]]:
        """The files of one commit, data replaced by `.dvc` pointers and ignored by Git."""
        locked: set[str] = set()  # a pipeline already tracks these
        for path in tree:
            if path.rsplit("/", 1)[-1] == "dvc.lock":
                folder = path[:-len("dvc.lock")]
                stages = load_yaml(self._text(path, tree), path).get("stages")
                for stage in stages.values() if isinstance(stages, dict) else []:
                    locked |= {folder + str(o.get("path")) for o in (stage or {}).get("outs") or [] if isinstance(o, dict)}
        data = {p for p, entry in tree.items() if not p.startswith(".dvc/") and not p.endswith(".dvc") and
                (Path(p).suffix.lower() in DATA_SUFFIXES or entry.get("size", 0) >= DVC_FROM)}
        data |= {p for p in locked if p in tree}
        files: list[tuple[int, str]] = []
        ignored: dict[str, list[str]] = {}
        for path in sorted(data):
            blob = self.pointer(path, tree[path])
            if path not in locked:
                files.append((blob, path + ".dvc"))
                folder, _, name = path.rpartition("/")
                ignored.setdefault(folder, []).append("/" + name)
        written = {p for _blob, p in files}
        for path in sorted(set(tree) - data - written):
            folder, _, name = path.rpartition("/")
            if name == ".gitignore" and folder in ignored:
                continue
            files.append((self.blob(path, tree[path], False), path))
        for folder, names in ignored.items():
            path = f"{folder}/.gitignore" if folder else ".gitignore"
            old = self._text(path, tree) if path in tree else b""
            have = set(old.decode("utf-8", "replace").splitlines())
            added = "".join(f"{n}\n" for n in names if n not in have).encode()
            joined = old + (b"" if not old or old.endswith(b"\n") else b"\n") + added
            files.append((self.made_blob(joined), path))
        for path, content in ((".dvc/config", b""), (".dvc/.gitignore", b"/config.local\n/tmp\n/cache\n")):
            if path not in tree:
                files.append((self.made_blob(content), path))
        return sorted(files, key=lambda f: f[1])

    def _with_lfs(self, tree: dict[str, Any]) -> list[tuple[int, str]]:
        attributes = b""
        if ".gitattributes" in tree:
            found = self.read(".gitattributes", tree[".gitattributes"])
            attributes = found.read_bytes()
            found.unlink()
        patterns = _lfs_patterns(attributes)
        files, added = [], []
        for path in sorted(tree):
            tracked = path != ".gitattributes" and _tracked(path, patterns)
            if not tracked and path != ".gitattributes" and tree[path].get("size", 0) >= self.lfs_from:
                tracked = True
                added.append(path)
            files.append((self.blob(path, tree[path], tracked), path))
        if added:  # large files without a rule get one, so that Git LFS gives them back
            lines = "".join(f"{p.replace(' ', '[[:space:]]')} filter=lfs diff=lfs merge=lfs -text\n" for p in added)
            joined = attributes + (b"" if not attributes or attributes.endswith(b"\n") else b"\n") + lines.encode()
            files = [f for f in files if f[1] != ".gitattributes"] + [(self.made_blob(joined), ".gitattributes")]
        return files

    def commit(self, data: dict[str, Any], parents: list[int] | list[int | str]) -> int:
        """`parents` are marks of this stream, or ids of commits the target already has."""
        tree = data["tree"]
        pathsafe.validate_tree_paths(tree)
        files = self._with_dvc(tree) if self.cache else self._with_lfs(tree)
        source = data.get("imported_from") or {}
        author = data.get("author")
        if not parents:
            self.out.write(f"reset {self.ref}\n".encode())
        mark = self.mark()
        self.out.write(f"commit {self.ref}\nmark :{mark}\n".encode())
        self.out.write(b"author " + _person(author, data["timestamp"]) + b"\n")
        self.out.write(b"committer " + _person(source.get("committer") or author, data["timestamp"]) + b"\n")
        self.data(str(data.get("message", "")).encode())
        for number, parent in enumerate(parents):
            name = f":{parent}" if isinstance(parent, int) else parent
            self.out.write(f"{'from' if not number else 'merge'} {name}\n".encode())
        self.out.write(b"deleteall\n")
        for blob, path in files:
            self.out.write(b"M 100644 :%d " % blob + _quoted(path) + b"\n")
        self.out.write(b"\n")
        return mark


def to_git(repo_root: Path, dest: Path, *, overwrite: bool = False, lfs_from: int = 50 * 1024 * 1024,
           dvc: bool = False) -> dict[str, Any]:
    """Every branch, tag and commit into a Git repository at `dest`. With `dvc`, data goes to a DVC cache instead."""
    summary = check("dvc" if dvc else "git", repo_root, dest, overwrite=overwrite)
    if shutil.which("git") is None:
        raise MigrationError("an export to Git needs `git` installed")
    order, commits, branches, tags = history(repo_root)
    dest.mkdir(parents=True, exist_ok=True)
    if not (dest / ".git").is_dir():
        _git(dest, "init", "-q")
        _git(dest, "config", "core.autocrlf", "false")  # files come out with the bytes they went in with
    with tempfile.TemporaryDirectory(prefix="av-export-") as scratch, tempfile.TemporaryFile() as errors:
        process = subprocess.Popen(["git", "-C", str(dest), "fast-import", "--quiet", "--force"],
                                   stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=errors)
        assert process.stdin is not None
        stream = _Stream(repo_root, dest, process.stdin, Path(scratch), lfs_from, dvc)  # type: ignore[arg-type]
        try:
            marks: dict[str, int] = {}
            for commit in order:
                marks[commit] = stream.commit(commits[commit], [marks[p] for p in commits[commit].get("parents") or []])
            for name, commit in sorted(branches.items()):
                process.stdin.write(f"reset refs/heads/{name}\nfrom :{marks[commit]}\n\n".encode())
            for name, commit in sorted(tags.items()):
                note = (refs.read_tag(repo_root, name) or {}).get("tag")
                if note:
                    process.stdin.write(f"tag {name}\nfrom :{marks[commit]}\n".encode())
                    time = note.get("time") or commits[commit]["timestamp"]
                    process.stdin.write(b"tagger " + _person(note.get("tagger"), time) + b"\n")
                    stream.data(str(note.get("message", "")).encode())
                else:
                    process.stdin.write(f"reset refs/tags/{name}\nfrom :{marks[commit]}\n\n".encode())
            process.stdin.close()
        except BrokenPipeError:  # git stopped reading: its message says why
            pass  # pragma: no cover - whether the pipe breaks before git has ended depends on timing
        except BaseException:
            process.kill()
            process.wait()
            raise
        if process.wait():
            errors.seek(0)
            raise MigrationError(f"git fast-import failed: {errors.read().decode('utf-8', 'replace').strip()[-300:]}")
    _git(dest, "update-ref", "-d", _SCRATCH)
    head, _commit = refs.head_state(repo_root)
    # the record branch of a migration holds no code: check it out only when there is nothing else
    shown = head if head in branches else next(iter(sorted(branches, key=lambda b: (b == RECORD_BRANCH, b))), None)
    if shown:
        _git(dest, "symbolic-ref", "HEAD", f"refs/heads/{shown}")
        _git(dest, "reset", "-q", "--hard")
    if dvc:
        return {**summary, "data_files": len(stream.data_files)}
    return {**summary, "large_files": len(stream.large)}
