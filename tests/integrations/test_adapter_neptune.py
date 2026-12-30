"""Folders in the layout and Parquet schema of neptune-exporter (its `model.py`)."""
import datetime as dt
import sys
from decimal import Decimal

import pytest

from av_integrations import adapters
from av_integrations.adapters.neptune import NeptuneSource
from av_plugin_sdk.errors import Damaged, NotFound, Unsupported
from av_plugin_sdk.testing import SourceConformance
from av_plugin_sdk.types import Scope
from golden_case import Golden

pa = pytest.importorskip("pyarrow")
pq = pytest.importorskip("pyarrow.parquet")

SCHEMA = pa.schema([
    ("project_id", pa.string()), ("run_id", pa.string()), ("attribute_path", pa.string()), ("attribute_type", pa.string()),
    ("step", pa.decimal128(18, 6)), ("timestamp", pa.timestamp("ms", tz="UTC")), ("int_value", pa.int64()),
    ("float_value", pa.float64()), ("string_value", pa.string()), ("bool_value", pa.bool_()),
    ("datetime_value", pa.timestamp("ms", tz="UTC")), ("string_set_value", pa.list_(pa.string())),
    ("file_value", pa.struct([("path", pa.string())])),
    ("histogram_value", pa.struct([("type", pa.string()), ("edges", pa.list_(pa.float64())), ("values", pa.list_(pa.float64()))]))])

WHEN = dt.datetime(2026, 1, 2, 3, 4, 5, tzinfo=dt.timezone.utc)


def row(run, path, kind, **values):
    return {**dict.fromkeys(SCHEMA.names), "project_id": "space/project", "run_id": run, "attribute_path": path,
            "attribute_type": kind, **values}


def write(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.Table.from_pylist(rows, schema=SCHEMA), path, compression="snappy")


@pytest.fixture
def export(tmp_path):
    root = tmp_path / "exports"
    group = root / "data" / "space_project_1a2b"
    write(group / "RUN-1_part_0.parquet", [
        row("RUN-1", "sys/name", "string", string_value="first"), row("RUN-1", "sys/state", "string", string_value="Inactive"),
        row("RUN-1", "sys/creation_time", "datetime", datetime_value=WHEN),
        row("RUN-1", "sys/tags", "string_set", string_set_value=["a", "b"]),
        row("RUN-1", "lr", "float", float_value=0.1), row("RUN-1", "epochs", "int", int_value=3),
        row("RUN-1", "amp", "bool", bool_value=True), row("RUN-1", "monitoring/cpu", "float", float_value=1.0),
        row("RUN-1", "loss", "float_series", step=Decimal("1"), timestamp=WHEN, float_value=0.5),
        row("RUN-1", "loss", "float_series", step=Decimal("0"), timestamp=WHEN, float_value=1.0),
        row("RUN-1", "loss", "float_series", step=Decimal("1.5"), float_value=float("nan")),
        row("RUN-1", "model", "file", file_value={"path": "RUN-1\\model.pt"}),
        row("RUN-1", "gone", "file", file_value={"path": "RUN-1/gone.pt"}),
        row("RUN-1", "out", "file", file_value={"path": "../data/space_project_1a2b/RUN-1_part_0.parquet"}),
        row("RUN-1", "none", "file", file_value=None)])
    write(group / "RUN-1_part_1.parquet", [
        row("RUN-1", "console", "string_series", step=Decimal("0"), string_value="hello"),
        row("RUN-1", "hist", "histogram_series", step=Decimal("0"), histogram_value={"type": "h", "edges": [0.0], "values": [1.0]}),
        row("RUN-1", "images", "file_series", step=Decimal("0"), file_value={"path": "shot.png"})])
    write(group / "RUN-2_part_0.parquet", [row("RUN-2", "sys/failed", "bool", bool_value=True)])
    files = root / "files"
    (files / "RUN-1").mkdir(parents=True)
    (files / "RUN-1" / "model.pt").write_bytes(b"weights")
    (files / "space_project_1a2b").mkdir()
    (files / "space_project_1a2b" / "shot.png").write_bytes(b"png")
    (group / "notes.parquet").write_bytes(b"not a run part")
    return root


class TestConformance(Golden, SourceConformance):
    @pytest.fixture(autouse=True)
    def _sample(self, export):
        self.where = str(export)

    def make_source(self, ctx):
        return NeptuneSource(ctx)

    def location(self):
        return self.where


def opened(location, scope=Scope()):
    source = NeptuneSource()
    return source, source.inspect(str(location), scope)


def test_runs_of_an_export(export):
    source, seen = opened(export)
    first, second = source.runs(Scope())
    assert (first.id, first.name, first.experiment, first.status) == ("RUN-1", "first", "space/project", "inactive")
    assert first.started == WHEN.isoformat() and second.status == "failed" and second.name == "RUN-2"
    assert first.params == {"lr": 0.1, "epochs": 3, "amp": True} and first.tags == {"a": "", "b": ""}
    [loss] = first.metrics
    assert [(p.step, p.value) for p in loss.points] == [(0, 1.0), (1, 0.5)]
    assert first.extra["not_finite"] == {"loss": 1} and first.extra["fractional_steps"] == 1
    assert first.extra["series_not_plotted"] == {"console": 1, "hist": 1} and first.extra["sys"]["name"] == "first"
    files = {i.path: i for i in first.artifacts}
    assert set(files) == {"export/RUN-1_part_0.parquet", "export/RUN-1_part_1.parquet", "files/RUN-1/model.pt",
                          "files/shot.png"}
    assert source.open(files["files/RUN-1/model.pt"], 2).read() == b"ights"
    assert [w.code for w in seen.warnings] == ["files-missing", "files-missing"]
    assert opened(export / "data")[1].runs == 2 and [r.id for r in source.runs(Scope(), after="RUN-1")] == ["RUN-2"]


def test_what_is_refused(export, tmp_path):
    assert adapters.create("neptune").detect(str(tmp_path / "none")) is None
    assert NeptuneSource().detect(str(tmp_path)) is None
    with pytest.raises(NotFound, match="neptune-exporter"):
        opened(tmp_path)
    part = export / "data" / "space_project_1a2b" / "RUN-2_part_0.parquet"
    pq.write_table(pa.table({"run_id": ["x"]}), part)
    with pytest.raises(Damaged, match="lacks the columns"):
        opened(export)
    part.write_bytes(b"PAR1 not really")
    with pytest.raises(Damaged, match="cannot be read"):
        opened(export)


def test_without_pyarrow(export, monkeypatch):
    monkeypatch.setitem(sys.modules, "pyarrow.parquet", None)
    with pytest.raises(Unsupported, match="migrate-neptune"):
        opened(export)
