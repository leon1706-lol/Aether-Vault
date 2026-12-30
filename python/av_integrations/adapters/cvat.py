"""CVAT: a project or task backup ZIP on disk, or a server (`cvat://`, `cvat://projects/3`, `cvat://tasks/7`), which is
asked to make the same backup. One project or task is one revision: the files of its backup."""
from __future__ import annotations

import hashlib
import re
import shutil
import zipfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any, BinaryIO, ClassVar
from urllib.parse import quote

from av_plugin_sdk.base import Source
from av_plugin_sdk.errors import Damaged, NotFound, PluginError
from av_plugin_sdk.mapping import Field
from av_plugin_sdk.testing import safe_path
from av_plugin_sdk.types import Detection, FileItem, Inspection, Revision, Scope, Warn

from ..core.http import Http, stream_of
from ..core.limits import load_json

_ADDRESS = re.compile(r"cvat://(?:(projects|tasks)/(\d+))?/?")
_TASK = re.compile(r"task_(\d+)/task\.json")
_MAX = 100_000
_RATIO, _LARGE = 1000, 100 * 1024 * 1024  # a member this much larger than its packed size is a bomb
_WAIT = 3600


class CvatSource(Source):
    """CVAT projects and tasks with their images and annotations."""

    VERSION = "1.0.0"
    LEVEL = 2
    TESTED = "recorded"
    SUMMARY = "CVAT: project and task backups with images, labels and review state"
    CHECKED_AGAINST = ("https://github.com/cvat-ai/cvat/blob/develop/cvat/apps/engine/backup.py", "2026-12-28")
    MAPPING: ClassVar[tuple[Field, ...]] = (
        Field("images and video", "files"), Field("annotations", "files"), Field("labels and attributes", "files"),
        Field("project or task", "refs"), Field("status of projects, tasks and jobs", "imported_from.extra"),
        Field("users, assignees and comments", kind="not-mapped", note="a CVAT backup does not hold them"),
    )

    _http: Any = None
    _found: list[tuple[Revision, list[FileItem]]] | None = None
    target: tuple[str, str] | None = None
    archive: Path | None = None
    warnings: list[Warn]

    def _backup(self, location: str) -> Path | None:
        path = Path(location)
        if not path.is_file() or not zipfile.is_zipfile(path):
            return None
        with zipfile.ZipFile(path) as archive:
            names = set(archive.namelist())
        return path.resolve() if names & {"project.json", "task.json"} else None

    def detect(self, location: str) -> Detection | None:
        if _ADDRESS.fullmatch(location):
            return Detection("cvat", location, needs_auth=True)
        found = self._backup(location)
        return Detection("cvat", str(found)) if found else None

    def _client(self) -> Any:
        if self._http is None:
            connection = self.context.connection
            if self.context.http is None and (connection is None or not connection.url):
                raise NotFound("CVAT needs a connection with the server's address (`av connection add`)")
            secret = connection.secret if connection else ""
            self._http = self.context.http or Http(
                connection.url, headers={"Authorization": f"Bearer {secret}"} if secret else {},  # type: ignore[union-attr]
                allow_private=connection.options.get("allow_private") == "true")  # type: ignore[union-attr]
        return self._http

    def _ids(self, kind: str) -> Iterator[int]:
        seen = 0
        for page in range(1, _MAX + 1):
            body = self._client().json(f"api/{kind}", params={"page": page, "page_size": 500})
            for entry in body.get("results") or []:
                seen += 1
                if seen > _MAX:
                    raise Damaged(f"more than {_MAX} {kind}")
                if kind != "tasks" or not entry.get("project_id"):  # tasks of a project are in its backup
                    yield int(entry["id"])
            if not body.get("next"):
                return

    def _export(self, kind: str, number: int) -> Path:
        """Asks the server for a backup, waits for it and downloads it."""
        client = self._client()
        started = client.request("POST", f"api/{kind}/{number}/backup/export").json()
        identifier = str(started["rq_id"])
        waited, pause = 0.0, 1.0
        while True:
            self.context.check_cancelled()
            state = client.json(f"api/requests/{quote(identifier, safe='')}")
            if state.get("status") == "finished" and state.get("result_url"):
                break
            if state.get("status") == "failed":
                raise PluginError(f"CVAT could not make the backup: {str(state.get('message'))[:200]}")
            if waited > _WAIT:
                raise PluginError("CVAT did not finish the backup within an hour")
            self.context._sleep(pause)
            waited, pause = waited + pause, min(pause * 2, 15.0)
        path = self.context.temporary_folder() / "cvat" / f"{kind}-{number}.zip"
        path.parent.mkdir(parents=True, exist_ok=True)
        with stream_of(client, str(state["result_url"])) as data, open(path, "wb") as handle:
            shutil.copyfileobj(data, handle, 1 << 20)
        return path

    def _build(self, path: Path, label: str) -> tuple[Revision, list[FileItem]]:
        try:
            with zipfile.ZipFile(path) as archive:
                members = [m for m in archive.infolist() if not m.is_dir()]
                if len(members) > _MAX:
                    raise Damaged(f"more than {_MAX} files in the backup")
                for member in members:
                    if not safe_path(member.filename):
                        raise Damaged(f"the backup names {member.filename[:80]!r}, which is not a usable name")
                    if member.file_size > _LARGE and member.file_size > _RATIO * max(member.compress_size, 1):
                        raise Damaged(f"{member.filename} unpacks to far more than its size in the archive")
                names = {m.filename for m in members}
                root = "project.json" if "project.json" in names else "task.json"
                head = load_json(archive.read(root))
                tasks = []
                for name in ([root] if root == "task.json" else sorted(n for n in names if _TASK.fullmatch(n))):
                    task = load_json(archive.read(name))
                    marks = {"shapes": 0, "tags": 0, "tracks": 0}
                    beside = name[:-len("task.json")] + "annotations.json"
                    if beside in names:
                        for job in load_json(archive.read(beside)):
                            for kind in marks:
                                marks[kind] += len(job.get(kind) or [])
                    tasks.append({"name": str(task.get("name", "")), "status": str(task.get("status", "")),
                                  "subset": str(task.get("subset", "")),
                                  "jobs": [str(j.get("status", "")) for j in task.get("jobs") or []], **marks})
                title = str(head.get("name") or label)
                labels = [str(x.get("name")) for x in head.get("labels") or []]
                extra = {"kind": root[:-5], "labels": labels, "status": str(head.get("status", "")), "tasks": tasks}
        except (zipfile.BadZipFile, ValueError, KeyError, TypeError, AttributeError) as error:
            raise Damaged(f"{path.name} is not a usable CVAT backup: {error}") from error
        digest = hashlib.sha256("".join(f"{m.filename}\0{m.CRC}\0{m.file_size}\n"
                                        for m in sorted(members, key=lambda m: m.filename)).encode()).hexdigest()[:16]
        ref = re.sub(r"[^A-Za-z0-9._-]+", "-", title).strip("-.") or "backup"
        stamp = max((m.date_time for m in members), default=(1980, 1, 1, 0, 0, 0))
        time = "{:04d}-{:02d}-{:02d}T{:02d}:{:02d}:{:02d}Z".format(*stamp)
        revision = Revision(f"{label}@{digest}", time=time, message=f"CVAT {extra['kind']} {title}",
                            refs=(f"heads/{ref}",), extra=extra)
        folder = f"{label}/" if label else ""
        files = [FileItem(folder + m.filename, m.file_size, key=f"{path}\0{m.filename}")
                 for m in sorted(members, key=lambda m: m.filename)]
        return revision, files

    def _all(self) -> list[tuple[Revision, list[FileItem]]]:
        if self._found is None:
            if self.archive is not None:
                found = [self._build(self.archive, "")]
            elif self.target is not None:
                kind, number = self.target
                wanted = [(kind, int(number))] if kind else [
                    (k, n) for k in ("projects", "tasks") for n in self._ids(k)]
                found = [self._build(self._export(k, n), f"{k[:-1]}-{n}") for k, n in wanted]
            else:
                raise NotFound("no CVAT source was opened")
            self._found = found
        return self._found

    def inspect(self, location: str, scope: Scope) -> Inspection:
        match = _ADDRESS.fullmatch(location)
        self._found, self._http, self.warnings = None, None, []
        if match:
            self.target, self.archive = (match[1] or "", match[2] or "0"), None
        else:
            self.archive, self.target = self._backup(location), None
            if self.archive is None:
                raise NotFound(f"{location} is neither a CVAT address nor a CVAT backup")
            location = str(self.archive)
        chosen = list(self.revisions(scope))
        files = [item for revision in chosen for item in self.files(revision.id)]
        return Inspection("cvat", location, refs=tuple(ref for r in chosen for ref in r.refs), revisions=len(chosen),
                          files=len(files), bytes=sum(i.size for i in files), warnings=tuple(self.warnings))

    def revisions(self, scope: Scope, after: str | None = None) -> Iterator[Revision]:
        result = [r for r, _ in self._all()
                  if (not scope.since or r.time >= scope.since)
                  and (not scope.select or any(Path(r.refs[0][6:]).match(p) for p in scope.select))]
        if after is not None:
            ids = [r.id for r in result]
            result = result[ids.index(after) + 1:] if after in ids else result
        return iter(result)

    def files(self, revision: str) -> Iterator[FileItem]:
        for found, items in self._all():
            if found.id == revision:
                yield from items
                return
        raise NotFound(f"the backup {revision} is not there")

    def open(self, item: FileItem, offset: int = 0) -> BinaryIO:
        path, _, member = item.key.partition("\0")
        try:
            with zipfile.ZipFile(path) as archive:
                stream = archive.open(member)  # the file stays open as long as the member does
        except (OSError, KeyError, zipfile.BadZipFile) as error:
            raise NotFound(f"{item.path} is not in the backup") from error
        while offset:
            skipped = stream.read(min(offset, 1 << 20))
            if not skipped:
                break
            offset -= len(skipped)
        return stream  # type: ignore[return-value]

    def close(self) -> None:
        self._found = None
        if self.context._temporary is not None:
            shutil.rmtree(self.context._temporary / "cvat", ignore_errors=True)
