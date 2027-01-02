"""`av fs commit --into`: a folder mounted from a registry's project is committed into a repository named for it."""
import hashlib
import shutil
import types

import pytest
from click.testing import CliRunner

from av_cli.main import cli
from av_driver.errors import DriverError
from av_driver.fs.manager import MountManager
from av_engine import integrity
from av_sdk import storage
from tests.driver.filesystem import test_manager
from tests.driver.filesystem.test_manager import FakeAdapter, spec
from tests.driver.stubregistry import StubRegistry

home, repo = test_manager.home, test_manager.repo  # the manager tests' fixtures


@pytest.fixture
def registry(repo):
    served = StubRegistry(repo, project_id=storage.open_repository(repo).project_id)
    yield served
    served.stop()


@pytest.fixture
def mounted(home, repo, registry):
    adapter = FakeAdapter()
    manager = MountManager(adapter, wait=20)
    record = manager.mount({**spec(home, repo, name="far"), "repo": {"kind": "remote", "url": registry.url, "project": "demo"},
                            "ref": "main", "mode": "overlay"})
    host = adapter.hosts[record["path"]]
    yield manager, record, host
    for found in manager.listing():
        manager.unmount(found["id"], discard=True)


def write(host, name, data):
    handle = host.create(1, name)
    host.write(handle, 0, data)
    host.release(handle)


def read(host, name):
    handle = host.open(host.lookup(1, name))
    try:
        return host.read(handle, 0, 1 << 20)
    finally:
        host.release(handle)


def test_the_commit_goes_into_an_empty_folder_without_files_or_credentials(mounted, tmp_path, registry):
    manager, record, host = mounted
    write(host, "made.txt", b"made here")
    with pytest.raises(DriverError, match="--into"):
        manager.commit("far", "no place for it")
    kept = tmp_path / "kept"
    done = manager.commit("far", "from a registry folder", "cleanup", into=str(kept))
    local = storage.open_repository(kept)
    assert local.project_id == registry.project_id and local.resolve("cleanup").commit == done["commit"]
    assert set(local.resolve(done["commit"]).files) == {"a.txt", "made.txt"}
    assert [p.name for p in kept.iterdir()] == [".av"] and "remote_api_token" not in local.config
    # what was written is not on the registry, and still reads; what was not changed comes from the registry
    assert read(host, "made.txt") == b"made here" and read(host, "a.txt") == b"alpha\n"
    write(host, "more.txt", b"more")
    again = manager.commit("far", "once more", "cleanup")  # the folder is known now
    assert again["base"] == done["commit"] and read(host, "made.txt") == b"made here"


def test_a_clone_of_the_project_takes_the_commit_and_restore_points_still_work(mounted, repo, tmp_path):
    manager, record, host = mounted
    clone = tmp_path / "clone"
    shutil.copytree(repo, clone)
    write(host, "made.txt", b"made here")
    done = manager.commit("far", "into a clone", into=str(clone))
    assert storage.open_repository(clone).resolve(done["branch"]).commit == done["commit"]
    write(host, "later.txt", b"later")
    points = manager.restore_points("far", "list")["points"]
    manager.restore_points("far", "restore", points[0]["id"])  # the point before the commit: the registry's version
    assert read(host, "made.txt") == b"made here"


def test_another_project_or_a_folder_with_files_is_refused(mounted, tmp_path, monkeypatch):
    manager, _record, host = mounted
    write(host, "made.txt", b"made here")
    other = tmp_path / "other"
    other.mkdir()
    monkeypatch.chdir(other)
    assert CliRunner().invoke(cli, ["init"]).exit_code == 0
    with pytest.raises(storage.StorageError) as caught:
        manager.commit("far", "x", into=str(other))
    assert caught.value.reason == "other_project"
    full = tmp_path / "full"
    full.mkdir()
    (full / "notes.txt").write_text("mine")
    with pytest.raises(storage.StorageError) as caught:
        manager.commit("far", "x", into=str(full))
    assert caught.value.reason == "not_a_repo" and [p.name for p in full.iterdir()] == ["notes.txt"]


def test_into_is_for_registry_folders_only(home, repo):
    manager = MountManager(FakeAdapter(), wait=20)
    record = manager.mount({**spec(home, repo, name="near"), "mode": "overlay"})
    with pytest.raises(DriverError, match="registry"):
        manager.commit("near", "x", into=str(repo))
    manager.unmount(record["id"], discard=True)


def test_a_setup_that_was_cut_off_is_made_again_but_a_damaged_repository_is_not(mounted, tmp_path):
    manager, _record, host = mounted
    write(host, "made.txt", b"made here")
    damaged = tmp_path / "damaged"
    (damaged / ".av" / "commits").mkdir(parents=True)
    (damaged / ".av" / "commits" / "kept.json").write_text("{}")
    with pytest.raises((storage.StorageError, Exception)):
        manager.commit("far", "x", into=str(damaged))
    assert (damaged / ".av" / "commits" / "kept.json").read_text() == "{}" and not (damaged / ".av" / "HEAD").exists()
    cut = tmp_path / "cut"
    (cut / ".av" / "objects").mkdir(parents=True)
    done = manager.commit("far", "after all", into=str(cut))
    assert storage.open_repository(cut).resolve(done["branch"]).commit == done["commit"]


def test_what_is_fetched_into_the_folder_passes_fsck(mounted, tmp_path):
    manager, record, host = mounted
    write(host, "made.txt", b"made here")
    kept = tmp_path / "kept"
    manager.commit("far", "checked", into=str(kept))
    report = integrity.check(kept, has_remote=True)
    assert not report["corrupt"] and not report["missing"], report


@pytest.mark.parametrize("answer, words", [(OSError("cut"), "cut"), (None, "has no commit"),
                                           ({"hash": "0" * 64, "payload": "eJw="}, "does not match its hash")])
def test_a_record_the_registry_cannot_give_is_not_stored(registry, tmp_path, monkeypatch, answer, words):
    far = storage.open_remote(registry.url, "demo", None)

    def get_commit(_commit):
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(far.client, "get_commit", get_commit)
    with pytest.raises(storage.StorageError, match=words):
        storage.repository_beside(tmp_path / "kept", far, "0" * 64)
    assert not list((tmp_path / "kept" / ".av" / "commits").glob("*"))


def test_an_unpushed_commit_is_gone_back_to_through_the_folder_that_holds_it(mounted, tmp_path):
    manager, _record, host = mounted
    write(host, "one.txt", b"one")
    first = manager.commit("far", "first", into=str(tmp_path / "kept"))
    write(host, "two.txt", b"two")
    manager.commit("far", "second", into=str(tmp_path / "kept"))
    write(host, "three.txt", b"three")
    manager.restore_points("far", "create")
    points = manager.restore_points("far", "list")["points"]
    at_first = next(p["id"] for p in points if host.point_commit(p["id"]) == first["commit"])
    held, manager._find("far").local_root = manager._find("far").local_root, None
    with pytest.raises(storage.StorageError):
        manager.restore_points("far", "restore", at_first)
    manager._find("far").local_root = held
    manager.restore_points("far", "restore", at_first)
    assert manager._find("far").record["commit"] == first["commit"] and read(host, "one.txt") == b"one"


def test_what_the_folder_holds_compressed_is_unpacked_into_the_cache(mounted, tmp_path):
    manager, record, host = mounted
    plain, kept_elsewhere = b"packed " * 100, b"on the registry"
    digests = [hashlib.sha256(data).hexdigest() for data in (plain, kept_elsewhere)]

    class Objects:
        def raw_path_or_none(self, _digest):
            return None

        def has(self, digest):
            return digest == digests[0]

        def fetch(self, _digest, dest):
            dest.write_bytes(plain)
            return dest

    pieces = [types.SimpleNamespace(digest=d) for d in digests]
    fresh = types.SimpleNamespace(files={"f": types.SimpleNamespace(pieces=pieces)})
    manager._keep_written(manager._find("far"), types.SimpleNamespace(objects=Objects()), fresh, {"f": None, "gone": None})
    cache, scope = host.service.cache, host.service.scope
    with cache.open(scope, digests[0]) as held:
        assert held is not None
    assert digests[1] not in {row[0] for row in cache._db.execute("select digest from objects")}

