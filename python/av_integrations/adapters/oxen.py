"""An Oxen repository, read with the user's own `oxen` package. Oxen only shows a commit's files by restoring them, so
that happens in a temporary copy of the repository's `.oxen` folder."""
from __future__ import annotations

import re
import shutil
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, BinaryIO, ClassVar

from av_plugin_sdk.base import Source
from av_plugin_sdk.errors import Damaged, NotFound, Unsupported
from av_plugin_sdk.mapping import Field
from av_plugin_sdk.types import Detection, FileItem, Identity, Inspection, Revision, Scope

from .runsource import inside

_STAMP = re.compile(r"(\d{4}-\d\d-\d\d) (\d\d:\d\d:\d\d)(?:\.\d+)? ([+-])(\d\d):(\d\d)")
_MAX = 100_000


def _time(stamp: str) -> str:
    match = _STAMP.match(stamp)
    if not match:
        return ""
    moment = datetime.fromisoformat(f"{match[1]}T{match[2]}")
    shift = timedelta(hours=int(match[4]), minutes=int(match[5])) * (1 if match[3] == "+" else -1)
    return (moment - shift).replace(tzinfo=timezone.utc).isoformat().replace("+00:00", "Z")


def _library() -> Any:
    try:
        import oxen
    except ImportError as error:
        raise Unsupported("reading an Oxen repository needs the `oxenai` package",
                          next_step="Run `pip install oxenai`, then the command again.") from error
    return oxen


def _parents_first(commits: dict[str, Any]) -> list[Any]:
    ordered: list[Any] = []
    done: set[str] = set()
    for first in sorted(commits.values(), key=lambda c: (str(c.timestamp), c.id)):
        stack = [first]
        while stack:
            commit = stack[-1]
            waiting = [commits[p] for p in commit.parent_ids if p in commits and p not in done]
            if commit.id in done:
                stack.pop()
            elif waiting:
                if len(stack) > _MAX:
                    raise Damaged("the commit history has a circle")
                stack.extend(waiting)
            else:
                stack.pop()
                done.add(commit.id)
                ordered.append(commit)
    return ordered


class OxenSource(Source):
    """Oxen repositories with their commits and branches."""

    VERSION = "1.0.0"
    LEVEL = 3
    TESTED = "real"
    SUMMARY = "Oxen: commits, branches and files"
    CHECKED_AGAINST = ("https://github.com/oxen-ai/Oxen", "2026-12-28")
    MAPPING: ClassVar[tuple[Field, ...]] = (
        Field("commit", "revision"), Field("parents", "revision.parents"), Field("message", "revision.message"),
        Field("author", "revision.author"), Field("time", "revision.time"), Field("branch", "refs"),
        Field("files", "files"), Field("data frame schemas", kind="not-mapped", note="the oxenai package cannot read them"), Field("remotes", kind="not-mapped"),
    )

    _repo: Any = None
    _work: Path | None = None
    _found: tuple[list[Any], dict[str, list[str]]] | None = None
    shown = ""

    def detect(self, location: str) -> Detection | None:
        root = Path(location)
        if (root / ".oxen" / "HEAD").is_file():
            return Detection("oxen", str(root.resolve()))
        return None

    def _open(self, location: str) -> str:
        found = self.detect(location)
        if not found:
            raise NotFound(f"{location} holds no Oxen repository (a `.oxen` folder)")
        oxen = _library()
        self.close()
        work = self.context.temporary_folder() / "oxen"
        shutil.rmtree(work, ignore_errors=True)
        shutil.copytree(Path(found.location) / ".oxen", work / "copy" / ".oxen")
        self._work, self._repo = work, oxen.Repo(str(work / "copy"))
        self.shown = found.location
        return found.location

    def _history(self) -> tuple[list[Any], dict[str, list[str]]]:
        if self._repo is None:
            raise NotFound("no Oxen repository was opened")
        if self._found is None:
            commits: dict[str, Any] = {}
            refs: dict[str, list[str]] = {}
            for branch in sorted(self._repo.branches(), key=lambda b: b.name):
                refs.setdefault(str(branch.commit_id), []).append(f"heads/{branch.name}")
                self._repo.checkout(branch.name)
                for commit in self._repo.log():
                    commits[commit.id] = commit
                    if len(commits) > _MAX:
                        raise Damaged(f"more than {_MAX} commits")
            self._found = _parents_first(commits), refs
        return self._found

    def inspect(self, location: str, scope: Scope) -> Inspection:
        shown = self._open(location)
        chosen = list(self.revisions(scope))
        files: dict[str, int] = {}
        for revision in chosen:
            for item in self.files(revision.id):
                files[item.path] = item.size
        return Inspection("oxen", shown, refs=tuple(ref for r in chosen for ref in r.refs), revisions=len(chosen),
                          files=len(files), bytes=sum(files.values()))

    def revisions(self, scope: Scope, after: str | None = None) -> Iterator[Revision]:
        commits, refs = self._history()
        result = [
            Revision(c.id, tuple(c.parent_ids), Identity(str(c.author), str(c.email)), time=_time(str(c.timestamp)),
                     message=str(c.message), refs=tuple(refs.get(c.id, ())))
            for c in commits]
        if scope.since:
            result = [r for r in result if r.time >= scope.since]
        if not scope.history:
            result = [r for r in result if r.refs]
        if after is not None:
            ids = [r.id for r in result]
            result = result[ids.index(after) + 1:] if after in ids else result
        return iter(result)

    def _tree(self, revision: str) -> Path:
        """The files of one commit, restored once into their own folder."""
        assert self._work is not None
        kept = self._work / "trees" / revision
        if not kept.is_dir():
            if revision not in {c.id for c in self._history()[0]}:
                raise NotFound(f"the commit {revision} is not there")
            copy = self._work / "copy"
            for entry in copy.iterdir():
                if entry.name != ".oxen":
                    shutil.rmtree(entry) if entry.is_dir() else entry.unlink()
            self._repo.restore(".", source=revision)
            kept.mkdir(parents=True)
            for entry in copy.iterdir():
                if entry.name != ".oxen":
                    shutil.move(str(entry), str(kept / entry.name))
        return kept

    def files(self, revision: str) -> Iterator[FileItem]:
        tree = self._tree(revision)
        for path in sorted(p for p in tree.rglob("*") if p.is_file() and not p.is_symlink()):
            yield FileItem(path.relative_to(tree).as_posix(), path.stat().st_size, key=revision)

    def open(self, item: FileItem, offset: int = 0) -> BinaryIO:
        path = inside(self._tree(item.key), item.path)
        if path is None:
            raise NotFound(f"{item.path} is not there")
        handle = open(path, "rb")
        handle.seek(offset)
        return handle

    def close(self) -> None:
        self._repo, self._found = None, None
        if self._work is not None:
            shutil.rmtree(self._work, ignore_errors=True)
            self._work = None
