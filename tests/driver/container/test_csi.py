"""The CSI driver: node logic with stand-in mount processes, and the three services over real gRPC."""
from __future__ import annotations

import json
import socket
import threading

import pytest

grpc = pytest.importorskip("grpc")

from av_driver.container.csi import __main__ as entry  # noqa: E402
from av_driver.container.csi import csi_pb2 as pb  # noqa: E402
from av_driver.container.csi import csi_pb2_grpc as services  # noqa: E402
from av_driver.container.csi import driver, node as node_mod  # noqa: E402
from av_driver.errors import DriverError  # noqa: E402

CONTEXT = {"server": "https://registry", "ref": "main", "csi.storage.k8s.io/pod.name": "p",
           node_mod.TOKENS: json.dumps({"aether-vault": {"token": "sa-token"}})}


class Process:
    def __init__(self, spec_file, outcome):
        self.ended, self.killed = None, False
        spec = json.loads(spec_file.read_text())
        self.spec = spec
        if outcome == "ok":
            (spec_file.parent / "status.json").write_text(json.dumps({"version": 1, "ok": True}))
        elif outcome == "dies":
            self.ended = 1
        elif outcome != "silent":
            (spec_file.parent / "status.json").write_text(json.dumps({"version": 1, "ok": False, "reason": "mount_failed",
                                                                      "error": outcome}))

    def poll(self):
        return self.ended

    def terminate(self):
        self.ended = 0

    def wait(self, timeout=None):
        if self.ended is None:
            import subprocess

            raise subprocess.TimeoutExpired("mountproc", timeout)
        return self.ended

    def kill(self):
        self.killed, self.ended = True, -9


class World:
    def __init__(self, tmp_path, outcome="ok", limits=None, wait=5.0):
        self.now, self.outcome, self.processes, self.logins, self.released = 1000.0, outcome, [], [], []
        self.node = node_mod.Node(tmp_path / "state", start=self.start, login=self.login, release=self.released.append,
                                  clock=lambda: self.now, wait=wait)
        self.limits = limits

    def start(self, spec_file):
        process = Process(spec_file, self.outcome)
        self.processes.append(process)
        return process

    def login(self, server, token, project):
        self.logins.append((server, token, project))
        return {"token": f"avw_{len(self.logins)}", "project_id": "proj", "limits": self.limits}


def test_attributes_and_tokens_are_checked():
    assert node_mod.check_attributes(CONTEXT) == {"server": "https://registry", "ref": "main"}
    for bad, what in (({"server": "s", "ref": "m", "colour": "red"}, "unknown"), ({"ref": "m"}, "needs"), ({"server": "s"}, "needs"),
                      ({"server": "s", "ref": "m", "guarantee": "maybe"}, "guarantee")):
        with pytest.raises(DriverError, match=what):
            node_mod.check_attributes(bad)
    assert node_mod.service_account_token(CONTEXT, {}) == "sa-token"
    assert node_mod.service_account_token({node_mod.TOKENS: "[]"}, {"token": "from-secret"}) == "from-secret"
    with pytest.raises(DriverError, match="tokenRequests"):
        node_mod.service_account_token({node_mod.TOKENS: "{"}, {})


def test_publish_renew_unpublish(tmp_path):
    world = World(tmp_path, limits={"cache_gb": 1, "bandwidth_mbps": 80})
    target = str(tmp_path / "pod" / "data")
    context = {**CONTEXT, "commit": "c" * 64, "cacheLimitGb": "2", "bandwidthMbps": "8", "project": "proj"}
    world.node.publish("vol/1", target, context)
    spec = world.processes[0].spec
    assert spec["ref"] == "c" * 64 and spec["guarantee"] == "complete" and spec["shared"] and spec["mode"] == "read-only"
    assert spec["cache_limit"] == 2**30 and spec["bandwidth"] == 1_000_000 and spec["repo"]["project"] == "proj"
    credential = world.node._folder("vol/1") / "credential"
    assert credential.read_text() == "avw_1" and "avw_1" not in (credential.parent / "spec.json").read_text()

    world.node.publish("vol/1", target, context)  # republished at once: nothing to renew
    assert len(world.logins) == 1 and len(world.processes) == 1
    world.now += node_mod.RENEW_AFTER
    world.node.publish("vol/1", target, context)
    assert credential.read_text() == "avw_2" and world.logins[-1][2] == "proj" and len(world.processes) == 1

    world.node.unpublish("vol/1", target)
    assert world.released == [target] and not credential.parent.exists() and world.processes[0].ended == 0
    world.node.unpublish("vol/1", target)  # again: not an error


def test_unpublish_kills_a_mount_that_does_not_end_and_keeps_a_busy_folder(tmp_path):
    world = World(tmp_path)
    target = tmp_path / "pod"
    world.node.publish("v", str(target), CONTEXT)
    process = world.processes[0]
    process.terminate = lambda: None
    (target / "left").write_text("x")
    world.node.unpublish("v", str(target))
    assert process.killed and (target / "left").exists()


@pytest.mark.parametrize("outcome,message", [("--guarantee complete needs 9 bytes", "Set the volume attribute"),
                                             ("no FUSE here", "no FUSE here"), ("dies", "ended at once")])
def test_a_failed_mount_leaves_nothing(tmp_path, outcome, message):
    world = World(tmp_path, outcome)
    with pytest.raises(DriverError, match=message):
        world.node.publish("v", str(tmp_path / "pod"), CONTEXT)
    assert not world.node._folder("v").exists()


def test_a_mount_that_never_reports_times_out(tmp_path):
    world = World(tmp_path, "silent", wait=1.0)

    def tick():
        world.now += 0.6
        return world.now

    world.node._clock = tick
    with pytest.raises(DriverError, match="not ready"):
        world.node.publish("v", str(tmp_path / "pod"), {**CONTEXT, "guarantee": "on-demand", "bandwidthMbps": ""})
    for value in ("-1", "many"):
        with pytest.raises(DriverError, match="positive"):
            world.node.publish("v", str(tmp_path / "pod"), {**CONTEXT, "cacheLimitGb": value})


def test_recover_mounts_again_after_a_restart(tmp_path, capsys):
    first = World(tmp_path)
    target = str(tmp_path / "pod")
    first.node.publish("v", target, CONTEXT)
    assert first.node.recover() == []  # still running
    first.node.close()
    assert first.processes[0].ended == 0
    second = World(tmp_path)
    assert second.node.recover() == ["v"] and second.released == [target]
    second.processes[0].wait = lambda timeout=None: 0  # ends when asked
    second.node.close()
    third = World(tmp_path, "no FUSE here")
    assert third.node.recover() == [] and "could not be mounted again" in capsys.readouterr().err


def test_close_kills_what_does_not_end(tmp_path):
    world = World(tmp_path)
    world.node.publish("v", str(tmp_path / "pod"), CONTEXT)
    process = world.processes[0]
    process.terminate = lambda: None
    world.node.close()
    assert process.killed


def test_the_real_processes_and_the_exchange(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(node_mod.subprocess, "Popen", lambda command: seen.append(command))
    node_mod.spawn(tmp_path / "spec.json")
    assert seen[0][1:3] == ["-m", "av_driver.container.mountproc"]

    import requests

    class Answer:
        def __init__(self, code):
            self.status_code = code

        def json(self):
            return {"token": "avw_x"}

    codes = iter([200, 401])
    monkeypatch.setattr(requests, "post", lambda url, **kwargs: Answer(next(codes)))
    assert node_mod.exchange("https://registry/", "sa", None) == {"token": "avw_x"}
    with pytest.raises(DriverError, match="refused this service account"):
        node_mod.exchange("https://registry", "sa", "p")
    with pytest.raises(DriverError, match="cannot be asked"):
        node_mod.exchange("http://example.com", "sa", "p")  # no credential over plain HTTP


def free_port():
    with socket.socket() as found:
        found.bind(("127.0.0.1", 0))
        return found.getsockname()[1]


class Repository:
    def resolve(self, ref):
        return type("S", (), {"commit": "d" * 64})()


def capability(mode, block=False):
    access = pb.VolumeCapability.AccessMode(mode=mode)
    if block:
        return pb.VolumeCapability(block=pb.VolumeCapability.BlockVolume(), access_mode=access)
    return pb.VolumeCapability(mount=pb.VolumeCapability.MountVolume(), access_mode=access)


READ = capability(pb.VolumeCapability.AccessMode.MULTI_NODE_READER_ONLY)
MANY_WRITERS = capability(pb.VolumeCapability.AccessMode.MULTI_NODE_MULTI_WRITER)


def refused(call, request, code):
    with pytest.raises(grpc.RpcError) as error:
        call(request)
    assert error.value.code() == code
    return error.value.details()


def test_the_services_over_grpc(tmp_path, monkeypatch):
    monkeypatch.setattr(driver.storage, "open_remote", lambda *a: Repository())
    monkeypatch.setattr(driver.Controller.__init__, "__defaults__", (lambda *a: Repository(),))
    world = World(tmp_path)
    address = f"127.0.0.1:{free_port()}"
    server = driver.build(address, node=world.node, node_id="node-1", controller=True)
    server.start()
    try:
        with grpc.insecure_channel(address) as channel:
            identity, controller, node = (services.IdentityStub(channel), services.ControllerStub(channel),
                                          services.NodeStub(channel))
            assert identity.GetPluginInfo(pb.GetPluginInfoRequest()).name == driver.NAME
            assert identity.Probe(pb.ProbeRequest()).ready.value
            assert identity.GetPluginCapabilities(pb.GetPluginCapabilitiesRequest()).capabilities
            assert controller.ControllerGetCapabilities(pb.ControllerGetCapabilitiesRequest()).capabilities
            parameters = {"server": "https://registry", "ref": "main", "project": "p"}
            made = controller.CreateVolume(pb.CreateVolumeRequest(name="pvc-1", volume_capabilities=[READ],
                                                                  parameters=parameters, secrets={"token": "t"}))
            assert made.volume.volume_context["commit"] == "d" * 64
            pinned = controller.CreateVolume(pb.CreateVolumeRequest(
                name="pvc-2", volume_capabilities=[READ], parameters={"server": "s", "commit": "e" * 64}))
            assert pinned.volume.volume_context["commit"] == "e" * 64
            invalid = grpc.StatusCode.INVALID_ARGUMENT
            refused(controller.CreateVolume, pb.CreateVolumeRequest(name="x", volume_capabilities=[READ], parameters=parameters),
                    invalid)
            refused(controller.CreateVolume, pb.CreateVolumeRequest(name="x", volume_capabilities=[MANY_WRITERS]), invalid)
            refused(controller.CreateVolume, pb.CreateVolumeRequest(volume_capabilities=[READ]), invalid)
            assert controller.ValidateVolumeCapabilities(pb.ValidateVolumeCapabilitiesRequest(
                volume_id="v", volume_capabilities=[READ], volume_context=CONTEXT)).confirmed.volume_capabilities
            assert "block" in controller.ValidateVolumeCapabilities(pb.ValidateVolumeCapabilitiesRequest(
                volume_id="v", volume_capabilities=[capability(3, block=True)], volume_context=CONTEXT)).message
            unknown = pb.ValidateVolumeCapabilitiesRequest(volume_id="never-made", volume_capabilities=[READ])
            refused(controller.ValidateVolumeCapabilities, unknown, grpc.StatusCode.NOT_FOUND)
            made = pb.CreateVolumeRequest(name="never-made", volume_capabilities=[READ], parameters={"server": "http://r", "commit": "c" * 64})
            assert controller.CreateVolume(made).volume.volume_id == controller.CreateVolume(made).volume.volume_id == "never-made"
            assert controller.ValidateVolumeCapabilities(unknown).confirmed.volume_capabilities  # now it was made here
            made.capacity_range.required_bytes = 10
            refused(controller.CreateVolume, made, grpc.StatusCode.ALREADY_EXISTS)
            controller.DeleteVolume(pb.DeleteVolumeRequest(volume_id="never-made"))
            controller.DeleteVolume(pb.DeleteVolumeRequest(volume_id="v"))

            assert node.NodeGetInfo(pb.NodeGetInfoRequest()).node_id == "node-1"
            assert not node.NodeGetCapabilities(pb.NodeGetCapabilitiesRequest()).capabilities
            target = str(tmp_path / "pod")
            publish = pb.NodePublishVolumeRequest(volume_id="v", target_path=target, volume_capability=READ,
                                                  volume_context=CONTEXT)
            node.NodePublishVolume(publish)
            node.NodeUnpublishVolume(pb.NodeUnpublishVolumeRequest(volume_id="v", target_path=target))
            refused(node.NodePublishVolume, pb.NodePublishVolumeRequest(volume_id="v", target_path=target,
                                                                        volume_capability=MANY_WRITERS), invalid)
            refused(node.NodePublishVolume, pb.NodePublishVolumeRequest(
                volume_id="v", target_path=target, volume_capability=READ, volume_context={"server": "s", "ref": "m"}),
                    grpc.StatusCode.UNAUTHENTICATED)
    finally:
        server.stop(0).wait()


def test_the_controller_passes_registry_errors_on():
    from av_sdk import storage

    class Context:
        def abort(self, code, message):
            raise RuntimeError(f"{code.name}: {message}")

    class Broken:
        @driver.answering
        def call(self, request, context):
            raise storage.StorageError("auth_failed", "bad token", "auth_failed")

    with pytest.raises(RuntimeError, match="UNAUTHENTICATED"):
        Broken().call(None, Context())


def test_an_address_that_cannot_be_used_is_refused():
    with pytest.raises((DriverError, RuntimeError)):
        driver.build("256.0.0.1:1")


def test_main_serves_until_stopped(tmp_path, monkeypatch):
    built = []

    class Server:
        def start(self):
            built.append("start")

        def stop(self, grace):
            return type("E", (), {"wait": lambda self: built.append("stopped")})()

    monkeypatch.setattr(entry, "build", lambda endpoint, **kw: built.append(kw) or Server())
    stop = threading.Event()
    stop.set()
    leftover = tmp_path / "csi.sock"
    leftover.write_text("")
    assert entry.main(["--node-id", "n", "--state", str(tmp_path / "s"), "--endpoint", f"unix://{leftover}"], stop) == 0
    assert not leftover.exists() and built[0]["node"] is not None
    assert entry.main(["--controller", "--endpoint", "127.0.0.1:1"], stop) == 0
    with pytest.raises(SystemExit):
        entry.main([])


def test_metrics_add_up_the_volumes_and_never_go_down(tmp_path):
    world = World(tmp_path)
    for volume in ("a", "b"):
        world.node.publish(volume, str(tmp_path / volume), CONTEXT)
        status = world.node._folder(volume) / "status.json"
        status.write_text(json.dumps({"version": 1, "ok": True, "totals": {"mounts": 1, "served_bytes_total": 5, "open_files": 1}}))
    assert world.node.totals() == {"mounts": 2, "served_bytes_total": 10, "open_files": 2}
    world.node.unpublish("a", str(tmp_path / "a"))
    assert world.node.totals() == {"mounts": 1, "served_bytes_total": 10, "open_files": 1}


def test_main_serves_metrics_with_the_token(tmp_path, monkeypatch):
    import urllib.request

    port = free_port()
    monkeypatch.setenv("AV_CSI_METRICS_TOKEN", "scrape-me")
    answers = []

    class Server:
        def start(self):
            request = urllib.request.Request(f"http://127.0.0.1:{port}/metrics", headers={"Authorization": "Bearer scrape-me"})
            answers.append(urllib.request.urlopen(request, timeout=5).read().decode())

        def stop(self, grace):
            return type("E", (), {"wait": lambda self: None})()

    monkeypatch.setattr(entry, "build", lambda endpoint, **kw: Server())
    stop = threading.Event()
    stop.set()
    assert entry.main(["--node-id", "n", "--state", str(tmp_path / "s"), "--endpoint", "127.0.0.1:1",
                       "--metrics", f"0.0.0.0:{port}"], stop) == 0
    assert "av_driver_mounts 0" in answers[0]


def test_main_tells_the_mounts_about_neighbours_and_stops_them(tmp_path, monkeypatch):
    seen = []

    class Server:
        def start(self):
            pass

        def stop(self, grace):
            return type("E", (), {"wait": lambda self: None})()

    class Neighbours:
        def stop(self):
            seen.append("stopped")

    for name in (entry.cluster.SERVICE, entry.cluster.PORT, entry.cluster.AUTHORITY):
        monkeypatch.setenv(name, "")
    monkeypatch.setattr(entry, "build", lambda endpoint, **kw: Server())
    monkeypatch.setattr(entry.cluster, "serve", lambda registry: seen.append(registry) or Neighbours())
    monkeypatch.setattr(entry.storage, "allow_insecure", lambda url: seen.append(url))
    monkeypatch.setattr(entry.config, "configure", lambda sets: seen.append(sets["disk_cache_gb"]))
    stop = threading.Event()
    stop.set()
    base = ["--node-id", "n", "--state", str(tmp_path / "s"), "--endpoint", "127.0.0.1:1"]
    assert entry.main(base + ["--allow-insecure", "http://inside", "--cache-gb", "3", "--peers", "svc", "--peer-ca", "ca",
                              "--peer-registry", "https://registry"], stop) == 0
    assert seen == ["http://inside", "3", "https://registry", "stopped"]
    with pytest.raises(SystemExit):
        entry.main(base + ["--peers", "svc"], stop)


def test_publishing_again_after_the_mount_process_died_releases_the_old_mount_first(tmp_path):
    world = World(tmp_path)
    target = str(tmp_path / "pod" / "data")
    world.node.publish("vol-1", target, dict(CONTEXT))
    world.processes[0].ended = 1
    world.node.publish("vol-1", target, dict(CONTEXT))
    assert world.released == [target] and len(world.processes) == 2
