"""Delta Lake and Iceberg tables written by `deltalake` and `pyiceberg`, and compared with what those libraries say
each version holds; small hand-made logs for what they cannot write."""
import json
import shutil

import pytest

from av_integrations import remotes_io
from av_integrations import adapters
from av_integrations.adapters import iceberg, tabletree
from av_integrations.adapters.delta import DeltaSource, z85_uuid
from av_integrations.adapters.iceberg import IcebergSource
from av_plugin_sdk.context import Context
from av_plugin_sdk.errors import Damaged, NotFound, PluginError, Unsupported
from av_plugin_sdk.testing import SourceConformance
from av_plugin_sdk.types import FileItem, Scope
from golden_case import Golden

pa = pytest.importorskip("pyarrow")
deltalake = pytest.importorskip("deltalake")


def rows(values, part):
    return pa.table({"x": values, "part": [part] * len(values)})


@pytest.fixture(scope="module")
def made_delta(tmp_path_factory):
    path = str(tmp_path_factory.mktemp("delta") / "t")
    deltalake.write_deltalake(path, rows([1, 2], "a"), partition_by=["part"])
    deltalake.write_deltalake(path, rows([3], "b c"), mode="append")
    deltalake.DeltaTable(path).delete("x = 1")
    for i in range(9):
        deltalake.write_deltalake(path, rows([10 + i], "a"), mode="append")
    deltalake.DeltaTable(path).create_checkpoint()
    deltalake.write_deltalake(path, rows([99], "z"), mode="append")
    return path


class TestDeltaConformance(Golden, SourceConformance):
    @pytest.fixture(autouse=True)
    def _sample(self, made_delta):
        self.where = made_delta

    def make_source(self, ctx):
        return DeltaSource(ctx)

    def location(self):
        return self.where


def opened(source_class, location, scope=Scope()):
    source = source_class()
    return source, source.inspect(str(location), scope)


def export(source, revision, target):
    for item in source.files(revision):
        path = target / item.path
        path.parent.mkdir(parents=True, exist_ok=True)
        with source.open(item) as data:
            path.write_bytes(data.read())


def values(table):
    return sorted(table.to_pyarrow_table().column("x").to_pylist())


def test_every_delta_version_opens_again_from_an_export(made_delta, tmp_path):
    source, seen = opened(DeltaSource, made_delta)
    revisions = list(source.revisions(Scope()))
    assert [r.id for r in revisions] == [str(n) for n in range(13)] and seen.warnings == ()
    assert revisions[-1].refs == ("heads/main",) and revisions[2].message.endswith("DELETE")
    assert revisions[1].parents == ("0",) and revisions[0].extra["partition_columns"] == ["part"]
    for version in ("0", "1", "2", "11", "12"):
        export(source, version, tmp_path / version)
        again = deltalake.DeltaTable(str(tmp_path / version))
        assert again.version() == int(version)
        assert values(again) == values(deltalake.DeltaTable(made_delta, version=int(version)))


def test_delta_after_the_log_was_cleaned(made_delta, tmp_path):
    cleaned = tmp_path / "c"
    shutil.copytree(made_delta, cleaned)
    for version in range(12):
        (cleaned / "_delta_log" / f"{version:020}.json").unlink(missing_ok=version != 0)
    source, seen = opened(DeltaSource, cleaned)
    assert [r.id for r in source.revisions(Scope())] == ["11", "12"]
    assert [w.code for w in seen.warnings] == ["history-cleaned"]
    export(source, "12", tmp_path / "e")
    assert values(deltalake.DeltaTable(str(tmp_path / "e"))) == values(deltalake.DeltaTable(made_delta))
    (cleaned / "_delta_log" / f"{11:020}.checkpoint.parquet").unlink()
    with pytest.raises(Damaged, match="no checkpoint"):
        opened(DeltaSource, cleaned)


def test_delta_data_that_was_cleaned_up(made_delta, tmp_path):
    copy = tmp_path / "v"
    shutil.copytree(made_delta, copy)
    live = set(deltalake.DeltaTable(made_delta).file_uris())
    removed = 0
    for path in copy.rglob("*.parquet"):
        if "_delta_log" not in path.parts and not any(path.name in uri for uri in live):
            path.unlink()
            removed += 1
    assert removed
    source, seen = opened(DeltaSource, copy)
    assert "files-cleaned" in {w.code for w in seen.warnings}
    assert next(source.revisions(Scope())).extra["partial"]
    assert [r.id for r in source.revisions(Scope(history=False))] == ["12"]
    assert [r.id for r in source.revisions(Scope(since="2099-01-01"))] == ["12"]
    assert [r.id for r in source.revisions(Scope(), after="11")] == ["12"]


def log(root, version, *actions):
    folder = root / "_delta_log"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{version:020}.json").write_text("\n".join(json.dumps(a) for a in actions) + "\n\n", encoding="utf-8")


# the example of the protocol's "Deletion Vector Descriptor" section
EXAMPLE = "ab^-aqEH.-t@S}K{vb[*k^"
VECTOR = "ab/deletion_vector_d2c639aa-8816-431a-aaf6-d3fe2512ff61.bin"


def test_deletion_vectors(tmp_path):
    assert z85_uuid(EXAMPLE[-20:]) == "d2c639aa-8816-431a-aaf6-d3fe2512ff61"
    root = tmp_path / "dv"
    add = {"path": "f.parquet", "partitionValues": {}, "size": 1}
    vector = {"storageType": "u", "pathOrInlineDv": EXAMPLE}
    log(root, 0, {"add": add}, {"add": {**add, "path": "g.parquet", "deletionVector": {"storageType": "i", "pathOrInlineDv": "x"}}},
        {"add": {**add, "path": "h.parquet", "deletionVector": {"storageType": "p", "pathOrInlineDv": "mine.bin"}}})
    log(root, 1, {"remove": {"path": "f.parquet"}}, {"add": {**add, "deletionVector": vector}})
    for name in ("f.parquet", "g.parquet", "h.parquet", "mine.bin", VECTOR):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(b"x")
    source, seen = opened(DeltaSource, root)
    last = {i.path for i in source.files("1")}
    assert {"f.parquet", "g.parquet", "h.parquet", "mine.bin", VECTOR} <= last and seen.warnings == ()
    assert VECTOR not in {i.path for i in source.files("0")}
    with pytest.raises(NotFound, match="version 7"):
        list(source.files("7"))


@pytest.mark.parametrize("actions,error,needle", [
    ([{"add": {"path": "a", "deletionVector": {"storageType": "u", "pathOrInlineDv": "short"}}}], Damaged, "no valid file"),
    ([{"add": {"path": "a", "deletionVector": {"storageType": "u", "pathOrInlineDv": '"' * 20}}}], Damaged, "no valid file"),
    ([{"add": {"path": "a", "deletionVector": {"storageType": "u", "pathOrInlineDv": "#" * 20}}}], Damaged, "no valid file"),
    ([{"sidecar": {"path": "x"}}], Unsupported, "sidecar"),
    ([[1]], Damaged, "something else"),
])
def test_delta_logs_that_are_refused(tmp_path, actions, error, needle):
    log(tmp_path, 0, *actions)
    with pytest.raises(error, match=needle):
        opened(DeltaSource, tmp_path)


def test_delta_gaps_and_other_places(tmp_path, made_delta, monkeypatch):
    log(tmp_path / "g", 0, {"commitInfo": {}})
    log(tmp_path / "g", 2, {"commitInfo": {}})
    with pytest.raises(Damaged, match="version 1"):
        opened(DeltaSource, tmp_path / "g")
    with pytest.raises(NotFound, match="not a Delta table"):
        opened(DeltaSource, tmp_path)
    assert DeltaSource().detect(str(tmp_path / "none")) is None and adapters.create("delta").detect(made_delta)
    for call in (lambda: list(DeltaSource().revisions(Scope())), lambda: DeltaSource().open(FileItem("x", 1, key="x"))):
        with pytest.raises(NotFound, match="no table"):
            call()
    monkeypatch.setitem(__import__("sys").modules, "pyarrow.parquet", None)
    cleaned = tmp_path / "c"
    shutil.copytree(made_delta, cleaned)
    (cleaned / "_delta_log" / f"{0:020}.json").unlink()
    with pytest.raises(Unsupported, match="migrate-tables"):
        opened(DeltaSource, cleaned)


def test_a_table_in_a_bucket(made_delta, monkeypatch):
    monkeypatch.setattr(remotes_io, "open_source", lambda *a, **k: remotes_io.FolderSource(made_delta))
    source, seen = opened(DeltaSource, "s3://bucket/table")
    local, _ = opened(DeltaSource, made_delta)
    for mine, theirs in zip(source.files("12"), local.files("12"), strict=True):
        assert mine.path == theirs.path
        assert source.open(mine, 3).read() == local.open(theirs, 3).read()
    item = next(iter(source.files("12")))

    class Short(remotes_io.FolderSource):
        def read(self, path, version, start, length):
            return b""

    source.tree.store.store = Short(made_delta)
    with pytest.raises(Damaged, match="ended early"):
        source.open(item).read()

    class Failing(Short):
        def read(self, path, version, start, length):
            raise remotes_io.SourceError("unreachable", "no answer")

    source.tree.store.store = Failing(made_delta)
    with pytest.raises(PluginError, match="no answer"):
        source.open(item).read()


def test_tree_limits(tmp_path, monkeypatch):
    (tmp_path / "f").write_bytes(b"12345")
    tree = tabletree.Tree(str(tmp_path), Context())
    with pytest.raises(NotFound):
        tree.open("../f")
    monkeypatch.setattr(tabletree, "MAX_METADATA", 2)
    with pytest.raises(Damaged, match="too large"):
        tree.read("f")


# Iceberg


@pytest.fixture(scope="module")
def made_iceberg(tmp_path_factory):
    pytest.importorskip("pyiceberg")
    pytest.importorskip("fastavro")
    from pyiceberg.catalog.sql import SqlCatalog

    root = tmp_path_factory.mktemp("iceberg")
    warehouse = (root / "wh").as_posix()
    (root / "wh").mkdir()
    catalog = SqlCatalog("c", uri=f"sqlite:///{(root / 'cat.db').as_posix()}", warehouse=f"file:{warehouse}")
    catalog.create_namespace("ns")
    table = catalog.create_table("ns.t", schema=pa.schema([("x", pa.int64())]))
    table.append(pa.table({"x": [1, 2]}))
    table.append(pa.table({"x": [3]}))
    table.delete("x = 1")
    history = table.history()
    table.manage_snapshots().create_tag(history[1].snapshot_id, "v1").create_branch(history[0].snapshot_id, "dev").commit()
    return root / "wh" / "ns" / "t", table


class TestIcebergConformance(Golden, SourceConformance):
    @pytest.fixture(autouse=True)
    def _sample(self, made_iceberg):
        self.where = str(made_iceberg[0])

    def make_source(self, ctx):
        return IcebergSource(ctx)

    def location(self):
        return self.where


def test_iceberg_snapshots_hold_what_pyiceberg_scans(made_iceberg):
    path, table = made_iceberg
    source, seen = opened(IcebergSource, path)
    revisions = list(source.revisions(Scope()))
    assert [r.id for r in revisions] == [str(s.snapshot_id) for s in table.metadata.snapshots] and seen.warnings == ()
    assert seen.refs == ("heads/dev", "heads/main", "tags/v1")
    assert revisions[1].parents == (revisions[0].id,) and "append" in revisions[0].message
    assert revisions[0].extra["summary"]["added-records"] == "2"
    for revision in revisions:
        data = {i.path for i in source.files(revision.id) if i.path.startswith("data/")}
        scanned = {task.file.file_path.rsplit("/", 1)[1] for task in table.scan(snapshot_id=int(revision.id)).plan_files()}
        assert {p.rsplit("/", 1)[1] for p in data} == scanned
        files = {i.path: i for i in source.files(revision.id)}
        assert any(p.endswith(".metadata.json") for p in files) and any("snap-" in p for p in files)
        assert all(len(source.open(i).read()) == i.size for i in files.values())
    assert [r.id for r in source.revisions(Scope(history=False))] == [r.id for r in revisions if r.refs]
    assert [r.id for r in source.revisions(Scope(), after=revisions[0].id)] == [r.id for r in revisions[1:]]
    assert len(list(source.revisions(Scope(since="2099-01-01")))) == len([r for r in revisions if r.refs])


def test_iceberg_with_files_gone_or_elsewhere(made_iceberg, tmp_path):
    copy = tmp_path / "t"
    shutil.copytree(made_iceberg[0], copy)
    next((copy / "data").iterdir()).unlink()
    _, seen = opened(IcebergSource, copy)
    assert "files-cleaned" in {w.code for w in seen.warnings}
    latest = sorted((copy / "metadata").glob("*.metadata.json"))[-1]
    document = json.loads(latest.read_text(encoding="utf-8"))
    document["location"] = "s3://elsewhere/table"
    latest.write_text(json.dumps(document), encoding="utf-8")
    _, seen = opened(IcebergSource, copy)
    assert {w.code for w in seen.warnings} == {"outside-table"}


def test_iceberg_what_is_refused(made_iceberg, tmp_path, monkeypatch):
    path = made_iceberg[0]
    assert IcebergSource().detect(str(tmp_path / "none")) is None and IcebergSource().detect(str(tmp_path)) is None
    with pytest.raises(NotFound, match="not an Iceberg table"):
        opened(IcebergSource, tmp_path)
    for call in (lambda: list(IcebergSource().revisions(Scope())), lambda: IcebergSource().open(FileItem("x", 1, key="x"))):
        with pytest.raises(NotFound, match="no table"):
            call()
    (tmp_path / "metadata").mkdir()
    (tmp_path / "metadata" / "v1.metadata.json").write_text("[]", encoding="utf-8")
    with pytest.raises(Damaged, match="not table metadata"):
        opened(IcebergSource, tmp_path)
    source, _ = opened(IcebergSource, path)
    with pytest.raises(NotFound, match="snapshot 5"):
        list(source.files("5"))
    with pytest.raises(Damaged, match="not a valid Avro"):
        iceberg._avro(b"nope", "x")
    monkeypatch.setattr(iceberg, "_MAX_SNAPSHOTS", 1)
    with pytest.raises(Damaged, match="more than"):
        opened(IcebergSource, path)
    monkeypatch.setitem(__import__("sys").modules, "fastavro", None)
    with pytest.raises(Unsupported, match="migrate-tables"):
        iceberg._avro(b"", "x")


def test_the_log_file_of_the_checkpoint_version_is_not_applied_twice(made_delta, tmp_path):
    cleaned = tmp_path / "c"
    shutil.copytree(made_delta, cleaned)
    for version in range(11):
        (cleaned / "_delta_log" / f"{version:020}.json").unlink()
    source, _ = opened(DeltaSource, cleaned)
    assert [r.id for r in source.revisions(Scope())] == ["11", "12"]
    export(source, "12", tmp_path / "e")
    assert values(deltalake.DeltaTable(str(tmp_path / "e"))) == values(deltalake.DeltaTable(made_delta))


def test_old_snapshots_without_a_name_are_left_out_by_date(made_iceberg, tmp_path):
    copy = tmp_path / "t"
    shutil.copytree(made_iceberg[0], copy)
    latest = sorted((copy / "metadata").glob("*.metadata.json"))[-1]
    document = json.loads(latest.read_text(encoding="utf-8"))
    document["refs"] = {}
    latest.write_text(json.dumps(document), encoding="utf-8")
    source, _ = opened(IcebergSource, copy)
    assert list(source.revisions(Scope(since="2099-01-01"))) == []
    assert len(list(source.revisions(Scope(history=False)))) == 1


def test_links_and_small_buffers(tmp_path, monkeypatch):
    (tmp_path / "a").write_bytes(b"1")
    monkeypatch.setattr(tabletree.os.path, "islink", lambda path: True)
    monkeypatch.setattr(tabletree.Path, "is_symlink", lambda path: path.name == "a")
    assert tabletree.Tree(str(tmp_path), Context()).sizes == {}
    stream = tabletree._Blocks(iter([b"abcd"]))
    assert stream.read(1) == b"a" and stream.read(9) == b"bcd" and stream.read(9) == b""


def test_delta_reader_versions_and_features(tmp_path):
    add = {"add": {"path": "f.parquet", "size": 1}}
    log(tmp_path / "new", 0, {"protocol": {"minReaderVersion": 4}}, add)
    with pytest.raises(Unsupported, match="versions 1 to 3"):
        opened(DeltaSource, tmp_path / "new")
    features = ["deletionVectors", "catalogManaged", "somethingLater"]
    log(tmp_path / "t", 0, {"protocol": {"minReaderVersion": 3, "readerFeatures": features}}, add)
    log(tmp_path / "t", 1, {"protocol": {"minReaderVersion": 3, "readerFeatures": features}})
    (tmp_path / "t" / "f.parquet").write_bytes(b"x")
    _, seen = opened(DeltaSource, tmp_path / "t")
    codes = [w.code for w in seen.warnings]
    assert codes == ["newer-format", "catalog-managed"] and "somethingLater" in seen.warnings[0].message


def test_an_iceberg_table_of_a_later_format_is_refused(made_iceberg, tmp_path):
    copy = tmp_path / "t"
    shutil.copytree(made_iceberg[0], copy)
    latest = sorted((copy / "metadata").glob("*.metadata.json"))[-1]
    document = json.loads(latest.read_text(encoding="utf-8"))
    latest.write_text(json.dumps({**document, "format-version": 4}), encoding="utf-8")
    with pytest.raises(Unsupported, match="format version 4"):
        opened(IcebergSource, copy)


def test_the_table_format_in_use_is_recorded(made_delta, made_iceberg):
    assert opened(DeltaSource, made_delta)[1].version.startswith("reader version ")
    assert opened(IcebergSource, made_iceberg[0])[1].version.startswith("format ")
