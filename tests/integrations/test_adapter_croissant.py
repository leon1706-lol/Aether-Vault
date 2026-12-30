"""Croissant descriptions, from a folder and from a web server."""
import functools
import hashlib
import json
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

import pytest

from av_integrations import adapters
from av_integrations.adapters.croissant import CroissantSource
from av_plugin_sdk.context import Connection, Context
from av_plugin_sdk.errors import Damaged, NotFound, Unsupported
from av_plugin_sdk.testing import SourceConformance
from av_plugin_sdk.types import Scope
from golden_case import Golden

DATA = b"a,b\n1,2\n" * 100


def description(files, **extra):
    return {"@context": {"@vocab": "https://schema.org/"}, "@type": "sc:Dataset",
            "conformsTo": "http://mlcommons.org/croissant/1.0", "name": "tiny", "license": "cc-by-4.0",
            "version": "1.0.0", "datePublished": "2026-01-02", "distribution": files, **extra}


def entry(name, url, data=DATA, **extra):
    return {"@type": "cr:FileObject", "@id": name, "name": name, "contentUrl": url,
            "contentSize": f"{len(data)} B", "sha256": hashlib.sha256(data).hexdigest(), **extra}


PARTS = [{"@type": "cr:FileSet", "@id": "set", "includes": "*.jpg", "containedIn": {"@id": "data.csv"}},
         {"@type": "cr:FileObject", "@id": "inner", "containedIn": {"@id": "data.csv"}, "contentUrl": "x"}]


def write(folder, files, **extra):
    folder.mkdir(exist_ok=True)
    (folder / "data.csv").write_bytes(DATA)
    (folder / "croissant.meta.json").write_text(json.dumps(description(files, **extra)), encoding="utf-8")
    return str(folder / "croissant.meta.json")


@pytest.fixture
def local(tmp_path):
    return write(tmp_path / "set", [entry("data.csv", "data.csv")] + PARTS)


class Quiet(SimpleHTTPRequestHandler):
    ranges = False

    def log_message(self, *args):
        pass


@pytest.fixture
def web(tmp_path):
    root = tmp_path / "web"
    server = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=str(root)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    write(root, [entry("data.csv", "data.csv"), entry("../x", f"{base}/other.bin", contentSize="800 B")])
    (root / "other.bin").write_bytes(DATA)
    yield f"{base}/croissant.meta.json"
    server.shutdown()
    server.server_close()


def context():
    return Context(connection=Connection("c", "croissant", "", "token", {"allow_private": "true"}))


class TestConformance(Golden, SourceConformance):
    @pytest.fixture(autouse=True)
    def _sample(self, local):
        self.where = local

    def make_source(self, ctx):
        return CroissantSource(ctx)

    def location(self):
        return self.where


def open_source(location, ctx=None):
    source = CroissantSource(ctx) if ctx else CroissantSource()
    return source, source.inspect(location, Scope())


def files_of(source):
    [revision] = source.revisions(Scope())
    assert list(source.revisions(Scope(), after=revision.id)) == []
    return revision, {item.path: item for item in source.files(revision.id)}


def test_a_local_dataset(local):
    source, seen = open_source(local)
    assert seen.files == 2 and seen.version == "1.0.0" and seen.warnings == ()
    revision, files = files_of(source)
    assert set(files) == {"croissant.json", "data.csv"} and revision.extra["license"] == "cc-by-4.0"
    assert revision.time == "2026-01-02" and source.open(files["data.csv"], 4).read() == DATA[4:]
    assert source.detect(local).platform == "croissant"


def test_over_the_web(web):
    source, seen = open_source(web, context())
    assert seen.files == 3 and seen.bytes > len(DATA)
    _, files = files_of(source)
    assert set(files) == {"croissant.json", "data.csv", "other.bin"} and files["other.bin"].size == 800
    for item in files.values():
        whole = source.open(item).read()
        assert source.open(item, 5).read() == whole[5:]
    assert source.open(files["data.csv"], 10**6).read() == b""
    assert source.detect(web).confidence == "likely" and source.detect("https://example.invalid/page") is None


@pytest.mark.parametrize("files,error,needle", [
    ([entry("a", "../outside")], Damaged, "outside its folder"),
    ([entry("a", "file:///etc/passwd")], Damaged, "outside its folder"),
    ([entry("a", "gone.csv")], NotFound, "not beside"),
    ([entry("", "")], Damaged, "no usable name"),
    ([entry("data.csv", "data.csv"), entry("data.csv", "data.csv")], Damaged, "both named"),
])
def test_what_is_refused(tmp_path, files, error, needle):
    with pytest.raises(error, match=needle):
        open_source(write(tmp_path / "bad", files))


def test_warnings_other_files_and_missing_things(tmp_path, web):
    source, seen = open_source(write(tmp_path / "s", [entry("data.csv", "data.csv", sha256="0" * 32, contentSize="about 1")],
                                     license=""))
    assert [w.code for w in seen.warnings] == ["no-license"]
    assert files_of(source)[1]["data.csv"].hashes == {}
    remote = write(tmp_path / "r", [entry("far.bin", "https://example.invalid/far.bin", contentSize="x")])
    assert [w.code for w in open_source(remote)[1].warnings] == ["size-unknown"]
    plain = tmp_path / "plain.json"
    plain.write_text("[1]", encoding="utf-8")
    broken = tmp_path / "broken.json"
    broken.write_text("{", encoding="utf-8")
    assert CroissantSource().detect(str(plain)) is None and CroissantSource().detect(str(broken)) is None
    assert adapters.create("croissant").detect(str(tmp_path)) is None
    with pytest.raises(Unsupported, match="Croissant"):
        open_source(str(plain))
    with pytest.raises(NotFound, match="is not there"):
        open_source(str(tmp_path / "none.json"))
    with pytest.raises(NotFound, match="no description"):
        list(CroissantSource().files("x"))
    big = tmp_path / "big.json"
    big.write_bytes(b" " * (16 * 1024 * 1024 + 1))
    assert CroissantSource().detect(str(big)) is None
    with pytest.raises(Damaged, match="too large"):
        open_source(str(big))


def test_a_web_description_may_not_name_local_files(web):
    source, _ = open_source(web, context())
    with pytest.raises(Damaged, match="not a web address"):
        source._resolve("file:///etc/passwd")


def test_a_newer_minor_version_is_read_and_a_newer_major_refused(tmp_path):
    parts = [entry("data.csv", "data.csv")]
    newer = write(tmp_path / "minor", parts, conformsTo="http://mlcommons.org/croissant/1.7")
    assert [w.code for w in open_source(newer)[0].inspect(newer, Scope()).warnings] == ["newer-format"]
    major = write(tmp_path / "major", parts, conformsTo="http://mlcommons.org/croissant/2.0")
    with pytest.raises(Unsupported, match="1.x"):
        open_source(major)[0].inspect(major, Scope())
