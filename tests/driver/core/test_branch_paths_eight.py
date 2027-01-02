"""Fall-backs of single calls: what happens when the system, a library or a registry says no."""
from __future__ import annotations

import asyncio
import contextlib
import os
import struct
import sys
import tarfile
import threading
import types

import pytest

from av_engine import gguf_header
from av_engine import blocklist
from av_engine import quiet
from av_driver import api, kernel, kernel_windows
from av_driver.core import metrics
from av_driver.data import gguf
from av_driver.errors import DriverError
from av_driver.fs import adapters
from av_driver.io import cli_bridge
from av_driver.tune import jobs as jobs_mod
from av_driver.tune import select
from av_sdk import storage

from ..cache.test_cmd_cache import av, data, run, safetensors, vault  # noqa: F401
from ..io.test_engine import blob, make, source  # noqa: F401


def test_platform_calls_say_no_elsewhere(monkeypatch):
    monkeypatch.setattr(kernel.ctypes, "CDLL", lambda *a, **k: "libc")
    assert kernel._libc() == "libc"
    monkeypatch.setattr(sys, "platform", "linux")
    assert quiet._full_screen() is False
    held = kernel_windows.Filter.__new__(kernel_windows.Filter)
    held.handle = 1
    held.close()
    assert held.handle is None


def test_the_windows_adapter_is_not_offered_elsewhere(monkeypatch):
    from av_driver.fs.adapters.windows import DokanAdapter

    monkeypatch.setattr(sys, "platform", "linux")
    assert DokanAdapter.__new__(DokanAdapter).available() is False


@pytest.mark.parametrize("there", [True, False])
def test_the_kernel_adapter_only_on_request(monkeypatch, there):
    from av_driver.fs.adapters import kernel as kernel_adapter

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(kernel_adapter.KernelAdapter, "available", lambda self: there)
    found = adapters.default_adapter("kernel")
    assert isinstance(found, kernel_adapter.KernelAdapter) if there else found is None


def test_recording_a_load_can_be_switched_off(monkeypatch, driver_home):
    monkeypatch.setenv("AV_DRIVER_METRICS", "off")
    before = metrics.gpu_totals()
    metrics.record_gpu(10, 1.0)
    assert metrics.gpu_totals() == before


def test_tuning_measures_a_card_and_lets_it_go(monkeypatch, driver_home):
    closed = []
    one = jobs_mod.Job("x", "x", (jobs_mod.Candidate("a", lambda: b"", 1),))
    for name in ("hashing", "ungrouping", "reading", "checksums", "transfer"):
        monkeypatch.setattr(jobs_mod, name, lambda *a, n=name, **k: jobs_mod.Job(n, n, one.candidates))
    monkeypatch.setattr(select, "_card", lambda: types.SimpleNamespace(close=lambda: closed.append(True)))
    result = select.tune_machine({"cpu": {"name": "x"}})
    assert {"checksums", "transfer"} <= set(result["choices"]) and closed == [True]


def test_a_rate_limit_that_gives_up_without_a_cancel_goes_on(make, source, monkeypatch):  # noqa: F811
    from av_driver.io import engine as engine_mod

    engine = make()
    engine.limiter = types.SimpleNamespace(acquire=lambda amount, cancelled: False)
    digest = source.add(blob())
    assert engine.submit(digest, 5000).result(5).read_bytes() == blob()
    monkeypatch.setattr(engine_mod, "PARALLEL_BYTES", 1000)
    monkeypatch.setattr(engine_mod, "RANGE_BYTES", 1000)
    other = source.add(blob(seed=3))
    assert engine.submit(other, 5000).result(5).read_bytes() == blob(seed=3)


def test_what_a_broken_download_left_in_the_staging_folder_is_removed(tmp_path):
    staging = tmp_path / ".driver-staging"
    staging.mkdir()
    (staging / "left.part").write_bytes(b"x")
    assert cli_bridge.download(types.SimpleNamespace(ranges_ignored=False), tmp_path, {}) == set()
    assert not staging.exists()


def test_an_endpoint_that_cannot_be_listened_on_is_said(monkeypatch):
    grpc = pytest.importorskip("grpc")
    from av_driver.container.csi import driver as csi

    class Server:
        def add_insecure_port(self, endpoint):
            return 0

        def __getattr__(self, name):
            return lambda *a, **k: None

    monkeypatch.setattr(grpc, "server", lambda *a, **k: Server())
    with pytest.raises(DriverError, match="cannot listen on"):
        csi.build("unix:///nowhere", controller=True)


def test_folders_and_sparse_members_of_a_tar_in_the_stored_index(tmp_path):
    path = tmp_path / "x.tar"
    with tarfile.open(path, "w") as made:
        folder = tarfile.TarInfo("in")
        folder.type = tarfile.DIRTYPE
        made.addfile(folder)
    assert blocklist.archive_index(path) == []


def test_a_gguf_header_that_names_its_alignment():
    key = b"general.alignment"
    header = gguf_header.MAGIC + struct.pack("<IQQ", 3, 0, 1) + struct.pack("<Q", len(key)) + key + struct.pack("<II", 4, 64)
    assert gguf_header.layout(header)[1] == 64


def test_without_the_compiled_core_the_server_ungroups_in_python(monkeypatch):
    from av_core import codec as objcodec

    monkeypatch.setitem(sys.modules, "aether_core", None)
    assert objcodec._native_ungroup() is None


def test_the_project_of_a_workload_and_what_its_commits_hold(monkeypatch):
    from av_server import workload

    class Db:
        def __init__(self, row):
            self.row = row

        async def get(self, model, key):
            return self.row

    row = types.SimpleNamespace(name="demo", tenant_id="t1")
    assert asyncio.run(workload._project_name(Db(row), "p", "t1")) == "demo"
    assert asyncio.run(workload._project_name(Db(row), "p", "t2")) is None
    found: set[str] = set()
    workload._collect([{"a": {"layers": [{"hash": "b" * 64}]}}], found)
    assert found == {"b" * 64}
    monkeypatch.setattr(workload, "_reachable", type(workload._reachable)())
    for number in range(66):
        commit = types.SimpleNamespace(hash=str(number), root_tree_hash=None)
        asyncio.run(workload.reachable(None, commit, None))
    assert len(workload._reachable) == 64 and "0" not in workload._reachable


def test_a_commit_holds_its_checksum_lists(vault, monkeypatch):  # noqa: F811
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    monkeypatch.setenv("AV_BLOCKLISTS", "1")
    monkeypatch.setattr(blocklist, "MIN_SIZE", 1000)
    (vault / "more.safetensors").write_bytes(safetensors({"c": os.urandom(1_200_000)}))
    av("add", "more.safetensors")
    av("commit", "-m", "more", "--no-upload")
    repository = storage.open_repository(vault)
    snapshot = repository.resolve("HEAD")
    lists = {piece.blocks for entry in snapshot.files.values() for piece in entry.pieces if piece.blocks}
    assert lists and lists <= repository.commit_digests(snapshot.commit)


def test_a_registry_repository_is_closed_after_a_plan_or_a_priority(vault, monkeypatch):  # noqa: F811
    from av_sdk import driver_repo

    closed = []
    real = driver_repo.open_spec

    def opened(spec):
        repository, scope = real(str(vault))
        holder = types.SimpleNamespace(resolve=repository.resolve, objects=repository.objects,
                                       close=lambda: closed.append(spec), project_id=repository.project_id)
        return holder, scope

    monkeypatch.setattr(driver_repo, "open_spec", opened)
    run("cache", "priority", "1", "--repo", "remote://demo", "--ref", "HEAD", json_mode=True)
    from click.testing import CliRunner

    from av_cli.main import cli

    CliRunner().invoke(cli, ["fs", "plan", "--repo", "remote://demo", "--ref", "HEAD"])
    CliRunner().invoke(cli, ["driver", "cache", "warm", "--repo", "remote://demo", "--ref", "HEAD"])
    assert len(closed) >= 3


def test_a_workload_credential_reads_object_by_object(tmp_path, monkeypatch):
    from tests.driver.stubregistry import StubRegistry

    (tmp_path / "repo" / ".av").mkdir(parents=True)
    registry = StubRegistry(tmp_path / "repo")
    try:
        with storage.open_remote(registry.url, "demo", "avw_token") as remote:
            assert remote.capabilities().batch_download is False
    finally:
        registry.stop()


def test_part_of_a_large_layer_needs_only_its_blocks(vault, monkeypatch):  # noqa: F811
    from av_driver.cache.ranged import RangedReader
    from av_driver.fs.host import read_entry

    weights = os.urandom(3 << 20)
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    monkeypatch.setenv("AV_BLOCKLISTS", "1")
    monkeypatch.setattr(blocklist, "MIN_SIZE", 1 << 20)
    (vault / "big.safetensors").write_bytes(safetensors({"w": weights}))
    av("add", "big.safetensors")
    av("commit", "-m", "big", "--no-upload")
    repository = storage.open_repository(vault)
    entry = repository.resolve("HEAD").files["big.safetensors"]
    layer = entry.pieces[1]
    assert layer.blocks

    asked = []

    class Counting:
        def read(self, digest, start=0, end=None, cancel=None):
            asked.append((digest, start, end))
            return repository.objects.read(digest, start, end)

    class Service:
        scope = "s"

        def __init__(self):
            self.cache = types.SimpleNamespace(may_read=lambda scope, digest: False)
            self.memory = None
            self.engine = types.SimpleNamespace(read_range=lambda held, digest, start, end: b"".join(held.read(digest, start, end)))

        def get(self, digest, size):
            return contextlib.nullcontext(types.SimpleNamespace(path=repository.objects.local_path(digest)))

        def read(self, *a):
            raise AssertionError("the whole layer was fetched")

    got = read_entry(entry, Service(), RangedReader(Service(), Counting(), None), layer.offset + 10, 100)
    assert got == weights[10:110]
    assert asked == [(layer.digest, 0, 1 << 20)]


def test_an_answer_that_refuses_the_signature_is_reported_as_such(monkeypatch, driver_home):
    from av_driver.core import ipc

    secret = b"s" * 32
    monkeypatch.setattr(ipc, "load_secret", lambda: secret)
    server = ipc.Server({"x": ipc.Method(lambda p: p)}, b"another secret, so every request fails")
    ipc.write_endpoint(server.address, 1, "1")
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with pytest.raises(DriverError) as caught, ipc.Client() as client:
            client.call("x")
        assert caught.value.reason == "auth_failed"
    finally:
        server.shutdown()
        server.server_close()


def test_pairing_and_group_words_reach_their_modules(monkeypatch, driver_home):
    done = []
    client = types.SimpleNamespace(join=lambda *a: done.append(("join", *a)),
                                   authority=lambda state: types.SimpleNamespace(revoke=lambda n: done.append(("cut", n))))
    group = types.SimpleNamespace(load=lambda: {"role": "authority"})
    peers = types.SimpleNamespace(revoke=lambda n: done.append(("revoke", n)))
    monkeypatch.setattr(api, "_fabric", lambda: (client, group))
    monkeypatch.setattr(api, "_peers", lambda: (None, peers))
    monkeypatch.setattr(api, "_listen_checked", lambda listen: listen)
    monkeypatch.setattr(api, "_started", lambda: None)
    monkeypatch.setattr(api, "fabric_status", lambda: {"joined": True})
    assert api.fabric_join("127.0.0.1:1", token="t", name="n") == {"joined": True}
    assert api.peer_revoke("pc") == {"name": "pc"} and api.fabric_revoke("node") == {"name": "node"}
    assert done == [("join", "t", "n", "127.0.0.1:1"), ("revoke", "pc"), ("cut", "node")]


def test_a_plugin_that_allows_plain_http_is_followed_by_its_mount_process(monkeypatch, tmp_path):
    from av_driver.container import mountproc

    allowed = []
    monkeypatch.setattr(mountproc.storage, "allow_insecure", allowed.append)

    class Refusing:
        def mount(self, spec):
            raise DriverError("mount_failed", "no")

    spec = {"path": str(tmp_path / "m"), "repo": {"url": "http://reg"}, "allow_insecure": True,
            "status_file": str(tmp_path / "status.json")}
    assert mountproc.serve(spec, threading.Event(), manager=Refusing()) != 0
    assert allowed == ["http://reg"]


def test_staged_copies_from_a_registry_obey_the_company_rules(monkeypatch, tmp_path):
    from av_driver.container import staged

    asked = []
    repository = types.SimpleNamespace(resolve=lambda ref: types.SimpleNamespace(commit="c" * 64, files={}))
    monkeypatch.setattr(staged, "open_repo", lambda repo: (repository, "s"))

    def refuse(*a):
        asked.append(a)
        raise DriverError("access_denied", "not allowed")

    monkeypatch.setattr(staged, "company_rules", refuse)
    with pytest.raises(DriverError, match="not allowed"):
        staged.export({"kind": "remote"}, "main", tmp_path / "out")
    assert asked[0][1:] == ("read-only", "c" * 64)


def test_a_stored_tensor_index_is_used_only_when_every_row_is_right():
    good = [128, [["w", 0, [2, 3], 0], ["q", 8, [32], 24]]]
    start, rows = gguf.from_stored(good)
    assert start == 128 and rows[0][0] == "w" and rows[0][2] == (2, 3) and rows[0][4] == 24
    for bad in (None, [128], ["128", []], [128, {}], [128, [["w", 0, [2]]]], [128, [[1, 0, [2], 0]]], [128, [["w", 0, "2", 0]]],
                [128, [["w", 0, [1] * 5, 0]]], [128, [["w", 0, [-1], 0]]], [128, [["w", "f32", [1], 0]]]):
        assert gguf.from_stored(bad) is None


def test_the_report_names_the_card_connection(monkeypatch, driver_home):
    from click.testing import CliRunner

    from av_cli.main import cli

    real = api.hardware
    monkeypatch.setattr(api, "hardware", lambda *a, **k: {**real(*a, **k), "pcie": ["PCIe 5.0 x16"]})
    result = CliRunner().invoke(cli, ["driver", "hardware"])
    assert "Graphics card connection: PCIe 5.0 x16." in result.output
