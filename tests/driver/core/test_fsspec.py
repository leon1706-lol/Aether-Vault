"""`av://` through fsspec and pandas, against a real repository."""
from __future__ import annotations

import os
import pickle
import subprocess
import sys

import pytest

fsspec = pytest.importorskip("fsspec")

from click.testing import CliRunner  # noqa: E402

from av_cli.main import cli  # noqa: E402
from av_driver import api  # noqa: E402
from av_driver.errors import DriverError  # noqa: E402
from av_driver.integrations.fsspec import AvFileSystem  # noqa: E402
from av_sdk import storage  # noqa: E402

DATA = os.urandom(200_000)


@pytest.fixture
def project(repo, tmp_path_factory, monkeypatch):
    numpy = pytest.importorskip("numpy")
    save_file = pytest.importorskip("safetensors.numpy").save_file

    monkeypatch.setenv("AV_DRIVER_HOME", str(tmp_path_factory.mktemp("avhome")))
    (repo / "data" / "deep").mkdir(parents=True)
    (repo / "data" / "blob.bin").write_bytes(DATA)
    (repo / "data" / "x.csv").write_bytes(b"a,b\n1,2\n")
    (repo / "data" / "deep" / "a#b.txt").write_bytes(b"odd name")
    save_file({"w": numpy.arange(6, dtype="float32")}, str(repo / "m.safetensors"))
    for args in (["add", "."], ["commit", "-m", "one", "--no-upload"]):
        assert CliRunner().invoke(cli, args).exit_code == 0
    api.enable([])
    AvFileSystem.clear_instance_cache()
    name = storage.open_repository(repo).project_id or repo.name
    yield repo, name
    AvFileSystem().invalidate_cache()
    AvFileSystem.clear_instance_cache()


def test_listing_reading_and_globbing(project):
    _repo, name = project
    fs = fsspec.filesystem("av")
    base = f"{name}@main"
    assert [n.rsplit("/", 1)[1] for n in fs.ls(f"av://{base}/data", detail=False)] == ["blob.bin", "deep", "x.csv"]
    assert fs.info(f"av://{base}/data")["type"] == "directory" and fs.info(f"av://{base}/data/x.csv")["size"] == 8
    assert fs.ls(f"av://{base}/data/x.csv", detail=False) == [f"{base}/data/x.csv"]
    assert sorted(fs.find(f"av://{base}/data")) == [f"{base}/data/blob.bin", f"{base}/data/deep/a%23b.txt", f"{base}/data/x.csv"]
    assert fs.cat_file(f"av://{base}/data/deep/a%23b.txt") == b"odd name"
    assert fs.cat_file(f"av://{base}/data/blob.bin", 10, 20) == DATA[10:20] and fs.cat_file(f"{base}/data/blob.bin", -5) == DATA[-5:]
    with fs.open(f"av://{base}/data/blob.bin") as handle:
        handle.seek(150_000)
        assert handle.read(100) == DATA[150_000:150_100]
    with fsspec.open(f"av://{base}/data/x.csv", "r") as handle:
        assert handle.read() == "a,b\n1,2\n"
    assert fs.cat_file(f"av://{base}/m.safetensors#tensor=w", 0, 4) == b"\0\0\0\0" and fs.info(f"{base}/m.safetensors#tensor=w")["size"] == 24
    assert fs.modified(f"{base}/data/x.csv").year >= 2026 and fs.ukey(f"{base}/data/x.csv") != fs.ukey(f"{base}/data/blob.bin")
    assert fs.ukey(f"{base}/data") == f"{base}/data"
    digest = fs.info(f"{base}/data/x.csv")["hash"]
    assert fs.cat_file(f"av://@sha256:{digest}") == b"a,b\n1,2\n" and fs.info(f"av://@sha256:{digest}")["type"] == "file"


def test_what_is_missing_and_what_is_refused(project):
    _repo, name = project
    fs = fsspec.filesystem("av")
    for missing in (f"{name}@main/nope", f"{name}@nobranch/data", "@sha256:" + "0" * 64):
        with pytest.raises(FileNotFoundError):
            fs.info(missing)
    assert not fs.exists(f"av://{name}@main/nope")
    with pytest.raises(IsADirectoryError):
        fs.cat_file(f"{name}@main/data")
    with pytest.raises(PermissionError):
        fs.open(f"{name}@main/data/x.csv", "wb")
    for call in (fs.rm, fs.mkdir, fs.touch):
        with pytest.raises(PermissionError):
            call(f"{name}@main/data/x.csv")
    with pytest.raises(DriverError, match="can move"):
        AvFileSystem(require_pinned=True).info(f"{name}@main/data/x.csv")
    with pytest.raises(DriverError, match="not an av"):
        fs.info("nonsense")


def test_one_instance_stays_on_one_version_and_survives_pickling(project):
    repo, name = project
    fs = fsspec.filesystem("av")
    assert fs.cat_file(f"{name}@main/data/x.csv") == b"a,b\n1,2\n"
    (repo / "data" / "x.csv").write_bytes(b"a,b\n3,4\n")
    for args in (["add", "."], ["commit", "-m", "two", "--no-upload"]):
        assert CliRunner().invoke(cli, args).exit_code == 0
    assert fs.cat_file(f"{name}@main/data/x.csv") == b"a,b\n1,2\n"
    fs.invalidate_cache()
    assert fs.cat_file(f"{name}@main/data/x.csv") == b"a,b\n3,4\n"
    again = pickle.loads(pickle.dumps(fs))
    assert again.cat_file(f"{name}@main/data/x.csv") == b"a,b\n3,4\n"


def test_pandas_in_a_fresh_process(project):
    """Found through the package's entry point: the program imports nothing of ours."""
    pytest.importorskip("pandas")
    repo, name = project
    code = f"import pandas; print(int(pandas.read_csv('av://{name}@main/data/x.csv').sum().sum()))"
    done = subprocess.run([sys.executable, "-c", code], cwd=repo, capture_output=True, text=True, timeout=200)
    assert done.stdout.strip() == "3", done.stderr
