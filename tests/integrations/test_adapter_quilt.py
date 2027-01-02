"""Quilt registries laid out as `quilt3` 8 writes them, in a folder and in a stand-in bucket; the public bucket
`quilt-example` when AV_TEST_LIVE=1."""
import base64
import hashlib
import io
import json
import os

import pytest

from av_integrations import remotes_io
from av_integrations import adapters
from av_integrations.adapters import quilt
from av_integrations.adapters.quilt import QuiltSource
from av_plugin_sdk.context import Context
from av_plugin_sdk.errors import Damaged, NotFound, PluginError
from av_plugin_sdk.testing import SourceConformance
from av_plugin_sdk.types import FileItem, Scope
from golden_case import Golden

ONE, TWO = b"x,y\n1,2\n", b"\0" * 100


def chunked(data, chunk=quilt._CHUNK):
    pieces = [hashlib.sha256(data[i:i + chunk]).digest() for i in range(0, len(data), chunk)]
    return base64.b64encode(hashlib.sha256(b"".join(pieces)).digest()).decode()


def entry(name, address, data, kind="sha2-256-chunked", meta=None):
    value = chunked(data) if kind == "sha2-256-chunked" else hashlib.sha256(data).hexdigest()
    return {"logical_key": name, "physical_keys": [address], "size": len(data),
            "hash": {"type": kind, "value": value}, "meta": meta or {}}


def manifest(entries, **head):
    return "\n".join(json.dumps(x) for x in [{"version": "v0", **head}, *entries]).encode()


def registry(root, address):
    """Three pointers of one package (the middle one unchanged) and one other package."""
    first = manifest([entry("a.csv", address("a.csv"), ONE, "SHA256")], message="first", user_meta={"owner": "me"})
    second = manifest([entry("a.csv", address("a.csv"), ONE), entry("sub/b.bin", address("sub/b.bin"), TWO,
                                                                    meta={"k": 1}), {"logical_key": "sub/", "meta": {"d": 1}}])
    other = manifest([entry("c", "s3://elsewhere/c", ONE)])
    files = {}
    for name, pointers in (("team/data", [(100, first), (200, first), (300, second)]), ("team/other", [(150, other)])):
        for stamp, content in pointers:
            top = hashlib.sha256(content).hexdigest()
            files[f".quilt/packages/{top}"] = content
            files[f".quilt/named_packages/{name}/{stamp}"] = top.encode()
            files[f".quilt/named_packages/{name}/latest"] = top.encode()
    return files


@pytest.fixture
def folder(tmp_path):
    root = tmp_path / "reg"
    for name, data in {**registry(root, lambda n: (root / "data" / n).as_uri()), "data/a.csv": ONE,
                       "data/sub/b.bin": TWO}.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(data)
    return root


class Bucket(remotes_io.Source):
    def __init__(self, files, prefix):
        self.files, self.prefix, self.asked = files, prefix, []

    def entries(self):
        for name, data in self.files.items():
            if name.startswith(self.prefix):
                yield remotes_io.Entry(name[len(self.prefix):], len(data), "v", 0.0)

    def read_version(self, path, version, offset, length):
        return self.read(path, version, offset, length)

    def read(self, path, version, offset, length):
        self.asked.append((path, version))
        if path == "data/a.csv" and self.files.get("fail"):
            raise remotes_io.SourceError("unreachable", "no answer")
        return self.files[self.prefix + path][offset:offset + length]


@pytest.fixture
def bucket(monkeypatch):
    files = {**registry(None, lambda n: f"s3://pkgs/data/{n}?versionId=7"), "data/a.csv": ONE, "data/sub/b.bin": TWO}
    made = []

    def opened(url, allow_private=False, env=None):
        prefix = url.partition("s3://pkgs")[2].strip("/")
        made.append(Bucket(files, prefix + "/" if prefix else ""))
        return made[-1]

    monkeypatch.setattr(remotes_io, "open_source", opened)
    return files, made


class TestConformance(Golden, SourceConformance):
    @pytest.fixture(autouse=True)
    def _sample(self, folder):
        self.where = str(folder)

    def make_source(self, ctx):
        return QuiltSource(ctx)

    def location(self):
        return self.where

    def scope(self):
        return Scope(select=("team/data",))  # the other package only refers to a file elsewhere


def test_packages_of_a_folder(folder):
    source = QuiltSource()
    seen = source.inspect(str(folder), Scope())
    assert seen.revisions == 3 and seen.files == 4 and [w.code for w in seen.warnings] == ["outside-files"]
    assert seen.refs == ("tags/team/data/100", "heads/team/data", "heads/team/other")
    first, second, other = source.revisions(Scope())
    assert first.message == "first" and first.extra["user_meta"] == {"owner": "me"} and second.parents == (first.id,)
    assert second.message == "Quilt package team/data" and second.extra["meta"] == {"sub/b.bin": {"k": 1}, "sub/": {"d": 1}}
    [a] = source.files(first.id)
    assert a.hashes == {"sha256": hashlib.sha256(ONE).hexdigest()}
    assert source.open(a).read() == ONE and source.open(a, 4).read() == ONE[4:]
    files = {i.path: i for i in source.files(second.id)}
    assert source.open(files["sub/b.bin"]).read() == TWO and source.open(files["sub/b.bin"], 90).read() == TWO[90:]
    assert source.open(files["sub/b.bin"], 500).read() == b""
    [c] = source.files(other.id)
    assert c.reference == "s3://elsewhere/c"
    with pytest.raises(NotFound, match="only referenced"):
        source.open(c)
    assert [r.id for r in source.revisions(Scope(history=False))] == [second.id, other.id]
    assert [r.id for r in source.revisions(Scope(), after=first.id)] == [second.id, other.id]
    assert [r.id for r in source.revisions(Scope(since="1970-01-01T00:04:00Z"))] == [second.id]
    selected = QuiltSource()
    assert selected.inspect(str(folder), Scope(select=("team/other",))).revisions == 1


def test_a_changed_file_is_refused(folder):
    source = QuiltSource()
    source.inspect(str(folder), Scope())
    second = list(source.revisions(Scope()))[1]
    item = [i for i in source.files(second.id) if i.path == "sub/b.bin"][0]
    (folder / "data" / "sub" / "b.bin").write_bytes(b"\1" * 100)
    with pytest.raises(Damaged, match="does not match"):
        source.open(item).read()
    (folder / "data" / "sub" / "b.bin").write_bytes(b"\0" * 99)
    with pytest.raises(Damaged, match="does not match"):
        source.open(item).read()


def test_files_outside_the_registry_need_a_setting(folder, tmp_path):
    outside = tmp_path / "out.csv"
    outside.write_bytes(ONE)
    content = manifest([entry("a.csv", outside.as_uri(), ONE)])
    top = hashlib.sha256(content).hexdigest()
    (folder / ".quilt" / "packages" / top).write_bytes(content)
    (folder / ".quilt" / "named_packages" / "team" / "data" / "400").write_text(top)
    for settings, referenced in (({}, True), ({"follow_files": True}, False)):
        source = QuiltSource(Context(settings=settings))
        source.inspect(str(folder), Scope(select=("team/data",)))
        [item] = source.files(list(source.revisions(Scope()))[-1].id)
        assert bool(item.reference) is referenced


def test_a_bucket(bucket):
    files, made = bucket
    source = QuiltSource()
    seen = source.inspect("quilt+s3://pkgs", Scope())
    assert seen.revisions == 3 and source.detect("quilt+s3://pkgs").platform == "quilt"
    first, second, _ = source.revisions(Scope())
    items = {i.path: i for i in source.files(second.id)}
    assert source.open(items["sub/b.bin"], 40).read() == TWO[40:]
    assert ("data/sub/b.bin", "7") in made[-1].asked
    [a] = source.files(first.id)
    assert source.open(a).read() == ONE and source.open(a, 2).read() == ONE[2:]
    files["fail"] = b"1"
    with pytest.raises(PluginError, match="no answer"):
        source.open(a).read()
    del files["fail"]
    files["data/a.csv"] = b""
    with pytest.raises(Damaged, match="ended early"):
        source.open(a).read()


def test_a_bucket_prefix(bucket):
    files, _ = bucket
    for name in list(files):
        files["deep/" + name] = files.pop(name)
    assert QuiltSource().inspect("quilt+s3://pkgs/deep", Scope()).revisions == 3


def test_what_is_refused(folder, tmp_path):
    assert adapters.create("quilt").detect(str(tmp_path)) is None
    assert adapters.create("quilt").detect("quilt+s3://") is None
    with pytest.raises(NotFound, match="neither"):
        QuiltSource().inspect(str(tmp_path), Scope())
    with pytest.raises(NotFound, match="was opened"):
        list(QuiltSource().revisions(Scope()))
    source = QuiltSource()
    source.inspect(str(folder), Scope())
    with pytest.raises(NotFound, match="is not there"):
        list(source.files("x"))
    with pytest.raises(NotFound):
        source.open(FileItem("x", 1))
    pointer = folder / ".quilt" / "named_packages" / "team" / "data" / "100"
    top = pointer.read_text()
    (folder / ".quilt" / "packages" / top).write_bytes(manifest([entry("../x", "s3://b/x", ONE)]))
    with pytest.raises(Damaged, match="not a usable name"):
        QuiltSource().inspect(str(folder), Scope())
    (folder / ".quilt" / "packages" / top).write_bytes(b"{")
    with pytest.raises(Damaged, match="cannot be read"):
        QuiltSource().inspect(str(folder), Scope())


def test_a_bucket_without_version_ids(bucket):
    files, made = bucket
    content = manifest([entry("a.csv", "s3://pkgs/data/a.csv", ONE)])
    top = hashlib.sha256(content).hexdigest()
    files[f".quilt/packages/{top}"] = content
    files[".quilt/named_packages/team/data/400"] = top.encode()
    source = QuiltSource()
    source.inspect("quilt+s3://pkgs", Scope())
    [item] = source.files(f"team/data@{top[:16]}")
    assert source.open(item).read() == ONE and ("data/a.csv", "") in made[-1].asked


def test_very_large_files_use_larger_pieces():
    assert quilt._Checked(io.BytesIO(), quilt._CHUNK * quilt._PARTS + 1, "", "f").chunk == 2 * quilt._CHUNK


def test_the_public_bucket():
    if os.environ.get("AV_TEST_LIVE") != "1":
        pytest.skip("AV_TEST_LIVE is not set")
    source = QuiltSource()
    seen = source.inspect("quilt+s3://quilt-example", Scope(select=("examples/hurdat",), history=False))
    [revision] = source.revisions(Scope(history=False))
    items = [i for i in source.files(revision.id) if i.key]
    assert seen.revisions == 1 and items
    smallest = min(items, key=lambda i: i.size)
    assert len(source.open(smallest).read()) == smallest.size


@pytest.mark.parametrize("size", [32, 40])
def test_pieces_are_hashed_like_quilt_does(monkeypatch, size):
    monkeypatch.setattr(quilt, "_CHUNK", 16)
    data = bytes(range(size))
    assert quilt._Checked(io.BytesIO(data), size, chunked(data, 16), "f").readall() == data


def test_very_long_metadata_is_left_out(folder, monkeypatch):
    monkeypatch.setattr(quilt, "_META", 0)
    source = QuiltSource()
    source.inspect(str(folder), Scope())
    assert all("meta" not in r.extra for r in source.revisions(Scope()))
