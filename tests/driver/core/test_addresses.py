"""`av://` addresses against a real repository: what they resolve to and what they hand out."""
from __future__ import annotations

import hashlib
import json
import os
import struct
from pathlib import Path

import pytest
from click.testing import CliRunner

from av_cli.main import cli
from av_driver import Driver, addresses, api
from av_driver.errors import DriverError
from av_sdk import storage

DATA = os.urandom(300_000)


def run(*args, code=0):
    result = CliRunner().invoke(cli, list(args))
    assert result.exit_code == code, (args, result.exit_code, result.output, result.exception)
    return result


@pytest.fixture
def project(repo, driver_home, monkeypatch):
    numpy = pytest.importorskip("numpy")
    save_file = pytest.importorskip("safetensors.numpy").save_file
    (repo / "data").mkdir()
    (repo / "data" / "blob.bin").write_bytes(DATA)
    (repo / "data" / "x.csv").write_bytes(b"a,b\n1,2\n")
    save_file({"w": numpy.arange(6, dtype="float32"), "v": numpy.ones(3, dtype="int64")}, str(repo / "m.safetensors"))
    run("add", ".")
    run("commit", "-m", "one", "--no-upload")
    api.enable([])
    name = storage.open_repository(repo).project_id or repo.name
    return repo, name, storage.open_repository(repo).resolve("HEAD").commit


def test_resolve_and_open_give_exactly_the_committed_bytes(project, tmp_path):
    repo, name, commit = project
    found = json.loads(run("--output", "json", "driver", "resolve", f"av://{name}@main/data/blob.bin").stdout)["data"]
    assert found["address"] == f"av://{name}@{commit}/data/blob.bin" and found["size"] == len(DATA) and found["kind"] == "file"
    folder = json.loads(run("--output", "json", "driver", "resolve", f"av://{name}@main/data").stdout)["data"]
    assert folder["kind"] == "folder" and folder["files"] == 2
    run("driver", "open", f"av://{name}@main/data/blob.bin", "-o", str(tmp_path / "out"))
    assert (tmp_path / "out").read_bytes() == DATA and not list(tmp_path.glob("*.av-part"))
    assert run("driver", "open", f"av://{name}@main/data/x.csv").stdout_bytes == b"a,b\n1,2\n"
    run("driver", "resolve", found["address"], "--require-pinned")
    run("driver", "resolve", f"av://{name}@main/data/blob.bin", "--require-pinned", code=15)
    run("--output", "json", "driver", "open", found["address"], code=15)
    run("driver", "open", f"av://{name}@main/data", code=15)
    run("driver", "resolve", f"av://{name}@main/none", code=15)
    run("driver", "resolve", "av://broken", code=15)


def test_ranges_tensors_and_folders(project, tmp_path):
    repo, name, commit = project
    with Driver.open() as driver, driver.address(f"av://{name}@main/data/blob.bin") as blob:
        assert blob.read(1000, 50) == DATA[1000:1050] and blob.read(len(DATA) - 2, 100) == DATA[-2:]
        assert [e.path for e in blob.files()] == ["data/blob.bin"]
    with addresses.open_address(f"av://{name}@main/m.safetensors#tensor=v") as tensor:
        assert tensor.read() == (1).to_bytes(8, "little") * 3 and tensor.size() == 24 and tensor.read(8, 8) == tensor.read()[:8]
        assert tensor.save(tmp_path / "t") == 24
    with addresses.open_address(f"av://{name}@main") as root:
        assert [e.path for e in root.files()] == ["data/blob.bin", "data/x.csv", "m.safetensors"]
        for call in (root.read, lambda: root.save(tmp_path / "root")):
            with pytest.raises(DriverError, match="folder"):
                call()
    with pytest.raises(DriverError, match="inside one file"):
        addresses.open_address(f"av://{name}@main/data#tensor=v")


def test_a_digest_opens_only_what_a_version_of_this_repository_holds(project, tmp_path_factory):
    repo, name, commit = project
    digest = hashlib.sha256(b"a,b\n1,2\n").hexdigest()
    entry = storage.open_repository(repo).resolve("HEAD").files["data/x.csv"]
    with addresses.open_address(f"av://@sha256:{entry.pieces[0].digest}") as found:
        assert found.read() == b"a,b\n1,2\n" and found.to_dict()["commit"] == commit
    layer = storage.open_repository(repo).resolve("HEAD").files["m.safetensors"].pieces[-1]
    with addresses.open_address(f"av://@sha256:{layer.digest}") as found:
        assert len(found.read()) == layer.size and found.entry.size == layer.size
    with pytest.raises(DriverError, match="inside a version"):
        with addresses.open_address(f"av://@sha256:{layer.digest}#tensor=v") as found:
            found.read()
    with pytest.raises(DriverError) as unknown:
        addresses.open_address("av://@sha256:" + "0" * 64)
    with pytest.raises(DriverError) as elsewhere:
        addresses.open_address(f"av://@sha256:{entry.pieces[0].digest}", repo=str(tmp_path_factory.mktemp("elsewhere")))
    assert str(unknown.value) == str(elsewhere.value) and unknown.value.reason == "not_found" and digest


def test_where_a_project_is_looked_for(project, tmp_path_factory, monkeypatch):
    repo, name, _commit = project
    assert addresses.locate(addresses.parse(f"av://{name}@main/a")) == str(Path(repo).resolve())
    assert addresses.locate(addresses.parse("av://other@main")) == "remote://other"
    assert addresses.locate(addresses.parse("av://backup/other@main")) == "remote://backup/other"
    assert addresses.locate(addresses.parse("av://p@main"), "remote://x") == "remote://x"
    assert addresses.locate(addresses.parse(f"av://r/{name}@main"), str(repo)) == str(Path(repo).resolve())
    with pytest.raises(DriverError, match="not project"):
        addresses.locate(addresses.parse("av://other@main"), str(repo))
    elsewhere = tmp_path_factory.mktemp("elsewhere")
    with pytest.raises(storage.StorageError, match="not inside"):
        addresses.locate(addresses.parse("av://p@main"), str(elsewhere))
    monkeypatch.chdir(elsewhere)
    assert addresses.locate(addresses.parse("av://p@main")) == "remote://p"


def test_nothing_is_opened_while_the_driver_is_off_or_not_enabled(project):
    _repo, name, _commit = project
    api.switch_off()
    with pytest.raises(DriverError) as off:
        api.open_address(f"av://{name}@main")
    assert off.value.reason == "switched_off"
    api.switch_on()
    api.disable()
    run("driver", "open", f"av://{name}@main/data/x.csv", code=28)


def test_with_cache_or_data_off_nothing_is_kept_and_nothing_parsed(project, driver_home):
    repo, name, _commit = project
    api.disable(["cache"])
    with addresses.open_address(f"av://{name}@main/data/blob.bin") as blob:
        assert blob.read() == DATA and list((driver_home / "tmp").iterdir())
    assert not list((driver_home / "tmp").iterdir()) and not (driver_home / "cache" / "objects").exists()
    with pytest.raises(DriverError, match="nothing to warm"):
        api.cache_warm(storage.open_repository(repo), "local", "main")
    api.disable(["data"])
    with addresses.open_address(f"av://{name}@main/m.safetensors#tensor=v") as tensor:
        with pytest.raises(DriverError, match="data module"):
            tensor.read()


def test_a_registry_project_is_read_with_its_own_scope(project, monkeypatch):
    """The registry stands in here: resolving is its job, the bytes then come through the same verified path."""
    repo, name, commit = project
    local = storage.open_repository(repo)
    asked = []

    class Registry:
        project_id, objects = "p-1", local.objects

        def resolve(self, ref):
            asked.append(ref)
            return local.resolve("HEAD")

    monkeypatch.setattr(storage, "remote_spec", lambda spec, root=None: {"url": "http://registry", "project": spec, "token": "t"})
    monkeypatch.setattr(storage, "open_remote", lambda url, wanted, token: Registry())
    with addresses.open_address("av://elsewhere@main/data/x.csv") as found:
        assert found.read() == b"a,b\n1,2\n" and found.repo == "remote://elsewhere"
        assert found.version.service.scope == storage.reader_scope("http://registry", "p-1", "t")
    digest = local.resolve("HEAD").files["data/x.csv"].hash
    with addresses.open_address(f"av://@sha256:{digest}", repo="remote://elsewhere", ref="v1") as found:
        assert found.read() == b"a,b\n1,2\n"
    assert asked == ["main", "v1"]
    with pytest.raises(DriverError, match="may read"):
        addresses.open_address("av://@sha256:" + "0" * 64, repo="remote://elsewhere")


def test_areas_of_dead_processes_are_removed(driver_home):
    from av_driver.cache import area

    for name in ("1-a", "2-b", "x-c"):
        (driver_home / "tmp" / name).mkdir(parents=True)
    assert area.sweep(lambda pid: pid == 1) == ["2-b"]
    assert sorted(p.name for p in (driver_home / "tmp").iterdir()) == ["1-a", "x-c"]


def test_a_read_registers_only_the_pieces_it_touches(project, monkeypatch):
    repo, name, _commit = project
    with Driver.open() as driver, driver.address(f"av://{name}@main/data/blob.bin") as blob:
        version, entry = blob.version, blob.entry
        piece = entry.pieces[0]
        others = [type(piece)(digest=f"{n:064x}", offset=piece.size + n, size=1, name=f"later{n}") for n in range(50)]
        longer = type(entry)(**{**{f: getattr(entry, f) for f in entry.__dataclass_fields__},
                                "size": entry.size + 50, "pieces": (*entry.pieces, *others)})
        granted: list[str] = []
        grant = version.cache.grant
        monkeypatch.setattr(version.cache, "grant", lambda scope, digest, *ttl: granted.append(digest) or grant(scope, digest, *ttl))
        for _ in range(3):
            assert version.read(longer, 0, 100) == DATA[:100]
        assert set(granted) <= {piece.digest, piece.blocks} and granted.count(piece.digest) <= 1


def test_reading_into_memory_gives_what_reading_gives(project, tmp_path, monkeypatch):
    repo, name, _commit = project
    monkeypatch.chdir(repo)
    big = os.urandom(20 << 20)
    (repo / "data" / "big.safetensors").write_bytes(
        struct.pack("<Q", len(header := json.dumps({"w": {"dtype": "U8", "shape": [len(big)], "data_offsets": [0, len(big)]}}).encode()))
        + header + big)
    (repo / "data" / "cdc.bin").write_bytes(os.urandom(12 << 20))
    run("add", "data")
    run("commit", "-m", "big", "--no-upload")
    for path in ("data/big.safetensors", "data/cdc.bin"):
        source = (repo / path).read_bytes()
        with Driver.open() as driver, driver.address(f"av://{name}@main/{path}") as opened:
            version, entry = opened.version, opened.entry
            buffer = bytearray(3 << 20)
            for offset in (0, 5, len(source) - (1 << 20), len(source) - 7, len(source) + 9, 9 << 20, 5):
                got = version.read_into(entry, offset, buffer)
                assert bytes(buffer[:got]) == source[offset:offset + len(buffer)] == version.read(entry, offset, len(buffer))
            first, second = bytearray(100), bytearray(200)
            assert version.read_many(entry, [(3, first), (1000, second)]) == 300
            assert bytes(first) == source[3:103] and bytes(second) == source[1000:1200]
    with Driver.open() as driver, driver.address(f"av://{name}@main/data/big.safetensors") as opened:
        tensors = opened.version.tensors("data/big.safetensors")
        start = tensors.tensors["w"].offset
        view = memoryview(bytearray(4 << 20))
        tensors.fill(start + 123, view)
        assert bytes(view) == big[123:123 + len(view)]
        with pytest.raises(DriverError, match="ended before"):
            tensors.fill(opened.entry.size - 10, view)
        tensors.into = None
        tensors.fill(start, view)
        assert bytes(view) == big[:len(view)]
