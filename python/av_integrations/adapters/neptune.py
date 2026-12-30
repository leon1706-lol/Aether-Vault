"""Neptune, from the folders its exporter writes (Parquet rows and downloaded files). The hosted service has ended, so
there is no live access."""
from __future__ import annotations

import datetime as dt
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any, ClassVar

from av_plugin_sdk.errors import Damaged, NotFound, Unsupported
from av_plugin_sdk.mapping import Field
from av_plugin_sdk.testing import safe_path
from av_plugin_sdk.types import Detection, FileItem, RunRecord, Scope, Warn

from .runsource import RunSource, inside, local_item, series_of

_PART = re.compile(r"(?P<run>.+)_part_(?P<number>\d+)\.parquet")
_COLUMNS = {"project_id", "run_id", "attribute_path", "attribute_type", "step", "timestamp", "file_value"}
_VALUES = {"float": "float_value", "int": "int_value", "string": "string_value", "bool": "bool_value",
           "datetime": "datetime_value", "string_set": "string_set_value"}


def _arrow() -> Any:
    try:
        import pyarrow.parquet
    except ImportError as error:
        raise Unsupported("reading a Neptune export needs pyarrow "
                          '(`pip install "aether-vault-lite[migrate-neptune]"`)') from error
    return pyarrow


def _time(value: Any) -> str:
    return value.astimezone(dt.timezone.utc).isoformat() if isinstance(value, dt.datetime) else ""


class NeptuneSource(RunSource):
    """Neptune exports: runs, parameters, series and files."""

    PLATFORM = "neptune"
    VERSION = "1.0.0"
    LEVEL = 3
    TESTED = "recorded"
    SUMMARY = "Neptune: folders written by neptune-exporter"
    CHECKED_AGAINST = ("https://github.com/neptune-ai/neptune-exporter/blob/main/src/neptune_exporter/model.py", "2026-12-28")
    MAPPING: ClassVar[tuple[Field, ...]] = (
        Field("run id", "run.id", "source-metadata"), Field("sys/name", "run.name"), Field("project", "run.experiment"),
        Field("sys/state", "run.status"), Field("sys/creation_time", "run.started"), Field("parameters", "run.params"),
        Field("sys/tags", "run.tags"), Field("float series", "run.metrics"), Field("files and file series", "files"),
        Field("string and histogram series", "files", "lossy", "kept in the original Parquet parts, not plotted"),
        Field("steps that are not whole numbers", "run.metrics", "lossy", "rounded down; the parts keep them"),
        Field("dashboards and reports", kind="not-mapped"),
    )

    data = files_root = Path()

    def _layout(self, location: str) -> tuple[Path, Path, Path] | None:
        """`(folder all files are in, data folder, files folder)`."""
        root = Path(location)
        if not root.is_dir():
            return None
        root = root.resolve()
        for base, data, files in ((root, root / "data", root / "files"), (root.parent, root, root.parent / "files")):
            # runs lie in `<project>/`, registry exports in `<project>/models/`
            if data.is_dir() and any(_PART.fullmatch(p.name) for depth in ("*", "*/*") for p in data.glob(f"{depth}/*.parquet")):
                return base, data, files
        return None

    def detect(self, location: str) -> Detection | None:
        found = self._layout(location)
        return Detection("neptune", str(found[1])) if found else None

    def _open_location(self, location: str) -> str:
        found = self._layout(location)
        if not found:
            raise NotFound(f"{location} is not a folder written by neptune-exporter")
        _arrow()
        self.root, self.data, self.files_root = found
        return str(self.data)

    def _runs(self, scope: Scope) -> Iterator[RunRecord]:
        parts: dict[tuple[str, str], list[tuple[int, Path]]] = {}
        for path in self.data.rglob("*.parquet"):
            found = _PART.fullmatch(path.name)
            if found and path.is_file() and not path.is_symlink():
                group = path.parent.relative_to(self.data).as_posix()
                parts.setdefault((group, found["run"]), []).append((int(found["number"]), path))
        for (group, _), numbered in sorted(parts.items()):
            yield self._run(group, [path for _, path in sorted(numbered)])

    def _rows(self, path: Path) -> Iterator[dict[str, Any]]:
        arrow = _arrow()
        try:
            table = arrow.parquet.ParquetFile(path)
            missing = _COLUMNS - set(table.schema_arrow.names)
            if missing:
                raise Damaged(f"{path.name} lacks the columns {', '.join(sorted(missing))}")
            for batch in table.iter_batches(batch_size=10_000):
                yield from batch.to_pylist()
        except (arrow.ArrowException, OSError) as error:
            raise Damaged(f"{path.name} cannot be read: {error}") from error

    def _run(self, group: str, parts: list[Path]) -> RunRecord:
        assert self.root is not None
        run_id = project = ""
        params: dict[str, Any] = {}
        metrics: dict[str, list[tuple[int, Any, str]]] = {}
        series: dict[str, int] = {}
        files: dict[str, FileItem] = {}
        fractional = 0
        for part in parts:
            for row in self._rows(part):
                run_id, project = str(row["run_id"]), str(row["project_id"])
                path, kind = str(row["attribute_path"]), str(row["attribute_type"])
                step = row["step"]
                if kind in _VALUES:
                    value = row.get(_VALUES[kind])
                    params[path] = _time(value) if kind == "datetime" else value
                elif kind == "float_series":
                    if step is not None and step != int(step):
                        fractional += 1
                    metrics.setdefault(path, []).append((int(step or 0), row.get("float_value"), _time(row["timestamp"])))
                elif kind in ("file", "file_series"):
                    self._file(group, row, files, run_id)
                else:
                    series[path] = series.get(path, 0) + 1
            item = local_item(self.root, part, f"export/{part.name}")
            files[item.path] = item
        plotted, unplotted = series_of(metrics)
        name = str(params.get("sys/name") or run_id)
        state = str(params.get("sys/state") or "").lower()
        if params.get("sys/failed") is True:
            state = "failed"
        started = str(params.get("sys/creation_time") or "")
        tags = {str(tag): "" for tag in params.get("sys/tags") or []}
        own = {k: v for k, v in params.items() if not k.startswith(("sys/", "monitoring/")) and v is not None}
        extra = self._extra(sys={k[4:]: v for k, v in params.items() if k.startswith("sys/") and v is not None},
                            series_not_plotted=series, not_finite=unplotted, fractional_steps=fractional)
        return RunRecord(run_id, name, project or group, state, started, "", own, tags, plotted, tuple(files.values()),
                         "", "", extra)

    def _file(self, group: str, row: dict[str, Any], files: dict[str, FileItem], run_id: str) -> None:
        assert self.root is not None
        relative = str((row.get("file_value") or {}).get("path") or "").replace("\\", "/")
        if not relative:
            return
        name = f"files/{relative}"
        found = None
        # relative to the files folder; model exports name it from there too
        for base in (self.files_root, self.files_root / group):
            if safe_path(relative) and base.is_dir():
                found = found or inside(base, relative)
        if found is None or self.files_root not in found.parents:
            self.warnings.append(Warn("files-missing", "a file of the run is not in the export", run_id))
            return
        files[name] = local_item(self.root, found, name)
