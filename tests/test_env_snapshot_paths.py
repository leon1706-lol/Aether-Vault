"""`av env` probes, snapshot lookup across local CAS / registry / run ids, pip targets and replay."""
import json
import subprocess
import sys
import types

import pytest
from av_core.errors import AVError
from click.testing import CliRunner

from python.av_areas.runs.service import env as cmd_env
from python.av_cli.core import env_snapshot_id
from python.av_cli.main import cli


def proc(rc=0, out="", err=""):
    return subprocess.CompletedProcess([], rc, stdout=out, stderr=err)


def test_gpu_probe_reads_nvidia_smi_and_nvcc(monkeypatch):
    def fake(cmd, **kw):
        if cmd[0] == "nvidia-smi":
            return proc(0, "RTX 4090, 550.1\nA100, 550.1\n, \n")
        return proc(0, "Cuda compilation tools, release 12.4, V12.4.131")

    monkeypatch.setattr(subprocess, "run", fake)
    info = cmd_env._gpu_and_cuda_info()
    assert info == {"gpu_names": ["RTX 4090", "A100"], "driver_version": "550.1", "device_count": 2,
                    "cuda_toolkit_version": "12.4"}


def test_gpu_probe_falls_back_to_torch(monkeypatch):
    def broken(cmd, **kw):
        raise FileNotFoundError(cmd[0])

    torch = types.SimpleNamespace(
        cuda=types.SimpleNamespace(is_available=lambda: True, device_count=lambda: 2,
                                   get_device_name=lambda i: f"gpu{i}"),
        version=types.SimpleNamespace(cuda="12.1"), initial_seed=lambda: 7)
    monkeypatch.setattr(subprocess, "run", broken)
    monkeypatch.setitem(sys.modules, "torch", torch)
    info = cmd_env._gpu_and_cuda_info()
    assert info["gpu_names"] == ["gpu0", "gpu1"] and info["cuda_toolkit_version"] == "12.1"
    assert cmd_env._collect(False)["observed"]


def test_gpu_probe_survives_everything_missing(monkeypatch):
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: proc(1))
    monkeypatch.setitem(sys.modules, "torch", None)
    info = cmd_env._gpu_and_cuda_info()
    assert info["gpu_names"] == [] and info["cuda_toolkit_version"] is None


def test_hostname_failure_is_none(monkeypatch):
    import socket

    monkeypatch.setattr(socket, "gethostname", lambda: (_ for _ in ()).throw(OSError()))
    assert cmd_env._safe_hostname() is None


def test_collect_records_seeds_and_full_freeze(monkeypatch):
    monkeypatch.setenv("SEED", "11")
    monkeypatch.setitem(sys.modules, "torch", types.SimpleNamespace(initial_seed=lambda: 5, cuda=types.SimpleNamespace(
        is_available=lambda: False), version=types.SimpleNamespace(cuda=None)))
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: proc(1))
    snap = cmd_env._collect(True)
    assert snap["freeze"] and any("==" in line for line in snap["freeze"])
    text = json.dumps(snap)
    assert "11" in text and "torch_initial_seed" in text


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    assert CliRunner().invoke(cli, ["init", "--mode", "local", "--yes", "--no-repl"]).exit_code == 0
    return tmp_path


def test_link_run_state_variants(repo):
    state = repo / ".av" / "run.json"
    assert cmd_env._link_run_state(repo, "s1") is False
    state.write_text("not json")
    assert cmd_env._link_run_state(repo, "s1") is False
    state.write_text("[1]")
    assert cmd_env._link_run_state(repo, "s1") is False
    state.write_text('{"run_id": "r"}')
    assert cmd_env._link_run_state(repo, "s1") is True
    assert cmd_env._link_run_state(repo, "s1") is True
    assert json.loads(state.read_text())["env_snapshot_id"] == "s1"


class Resp:
    def __init__(self, status, body=b"", data=None):
        self.status_code, self.content, self._data = status, body, data

    def json(self):
        return self._data


class Client:
    server_url = "http://r"

    def __init__(self, replies, up=True):
        self.replies, self.up = replies, up
        self.session = self

    def server_available(self):
        return self.up

    def get(self, url, **kw):
        reply = self.replies[url.rsplit("/", 1)[1]]
        if isinstance(reply, Exception):
            raise reply
        return reply


def make_snap():
    snap = {"snapshot_version": 2, "python": "3.12.1", "pins": {"click": "8.1.0"}, "env": {"x": 1}}
    return snap


def test_fetch_snapshot_by_id_paths(repo):
    snap = make_snap()
    sid = env_snapshot_id(snap)
    body = json.dumps(snap).encode()
    assert cmd_env.fetch_snapshot_by_id(repo, None, sid) is None
    assert cmd_env.fetch_snapshot_by_id(repo, Client({}, up=False), sid) is None
    assert cmd_env.fetch_snapshot_by_id(repo, Client({sid: Resp(404)}), sid) is None
    assert cmd_env.fetch_snapshot_by_id(repo, Client({sid: RuntimeError("x")}), sid) is None
    assert cmd_env.fetch_snapshot_by_id(repo, Client({sid: Resp(200, b"[1]")}), sid) is None
    assert cmd_env.fetch_snapshot_by_id(repo, Client({sid: Resp(200, json.dumps({"other": 1}).encode())}), sid) is None
    got = cmd_env.fetch_snapshot_by_id(repo, Client({sid: Resp(200, body)}), sid)
    assert got == snap
    cached = cmd_env.fetch_snapshot_by_id(repo, None, sid)
    assert cached == snap
    obj = repo / ".av" / "objects" / sid[:2] / sid[2:]
    obj.write_text("garbage")
    assert cmd_env.fetch_snapshot_by_id(repo, None, sid) is None
    obj.write_text("[1]")
    assert cmd_env.fetch_snapshot_by_id(repo, None, sid) is None


def test_resolve_replay_target_forms(repo, monkeypatch):
    snap = make_snap()
    sid = env_snapshot_id(snap)
    body = json.dumps(snap).encode()
    client = Client({sid: Resp(200, body), "run-1": Resp(200, data={"env_snapshot_id": sid}),
                     "run-2": Resp(200, data={}), "run-3": Resp(500), "run-4": RuntimeError("down")})
    import python.av_engine.client as client_mod

    monkeypatch.setattr(client_mod, "VaultClient", lambda *a, **k: client)
    assert cmd_env.resolve_replay_target(repo, None) == (None, None)
    assert cmd_env.resolve_replay_target(repo, "run-1") == (snap, "run run-1")
    assert cmd_env.resolve_replay_target(repo, "run-2") == (None, None)
    assert cmd_env.resolve_replay_target(repo, "run-3") == (None, None)
    assert cmd_env.resolve_replay_target(repo, "run-4") == (None, None)
    assert cmd_env.resolve_replay_target(repo, sid) == (snap, "snapshot id")
    client.up = False
    assert cmd_env.resolve_replay_target(repo, "run-1") == (None, None)
    monkeypatch.setattr(client_mod, "VaultClient", lambda *a, **k: (_ for _ in ()).throw(RuntimeError()))
    assert cmd_env.resolve_replay_target(repo, "f" * 64) == (None, None)


def test_resolve_replay_target_from_commit(repo, monkeypatch):
    snap = make_snap()
    sid = env_snapshot_id(snap)
    (repo / ".av" / "objects" / sid[:2]).mkdir(parents=True, exist_ok=True)
    (repo / ".av" / "objects" / sid[:2] / sid[2:]).write_text(json.dumps(snap))
    import python.av_engine.handoff as handoff

    monkeypatch.setattr(handoff, "load_commit", lambda root, target: {"env_snapshot_id": sid})
    assert cmd_env.resolve_replay_target(repo, "c" * 64)[1] == "commit " + "c" * 12


def test_pip_invocation_targets(repo, monkeypatch):
    import shutil
    import venv

    made = []
    monkeypatch.setattr(venv, "create", lambda path, with_pip=True: made.append(str(path)))
    monkeypatch.setattr(shutil, "which", lambda name: None)
    with pytest.raises(AVError, match="conda"):
        cmd_env._resolve_pip_invocation(repo, "s", None, "myenv", False)
    monkeypatch.setattr(shutil, "which", lambda name: "/bin/conda")
    prefix, desc = cmd_env._resolve_pip_invocation(repo, "s", None, "myenv", False)
    assert prefix[:4] == ["conda", "run", "-n", "myenv"] and "conda" in desc
    prefix, desc = cmd_env._resolve_pip_invocation(repo, "s", str(repo / "tv"), None, False)
    assert made == [str(repo / "tv")] and "activate" in desc
    prefix, _ = cmd_env._resolve_pip_invocation(repo, "s", None, None, True)
    assert prefix[0] == sys.executable
    prefix, desc = cmd_env._resolve_pip_invocation(repo, "snap", None, None, False)
    assert str(repo / ".av" / "replay-venv" / "snap") in made[1]


def test_validate_pins_outcomes(monkeypatch):
    replies = iter([proc(0), proc(1, "", "ERROR: No matching distribution found for x"),
                    proc(1, "", "boom\nERROR: other"), proc(1, "", ""), FileNotFoundError(), RuntimeError("bad")])

    def fake(cmd, **kw):
        r = next(replies)
        if isinstance(r, Exception):
            raise r
        return r

    monkeypatch.setattr(subprocess, "run", fake)
    result = cmd_env._validate_pins(["a", "b", "c", "d", "e", "f"])
    assert [r["status"] for r in result] == ["resolvable", "version-not-found", "unknown", "unknown", "unknown", "unknown"]
    assert result[4]["detail"] == "pip not found" and result[5]["detail"] == "bad"


def seeded(repo):
    snap = make_snap()
    sid = env_snapshot_id(snap)
    obj = repo / ".av" / "objects" / sid[:2]
    obj.mkdir(parents=True, exist_ok=True)
    (obj / sid[2:]).write_text(json.dumps(snap))
    return snap, sid


def invoke(*args, **kw):
    return CliRunner().invoke(cli, list(args), **kw)


def test_replay_flag_validation_and_missing_snapshot(repo):
    assert invoke("env", "replay", "--cuda", "12.4.1").exit_code == 15
    assert invoke("env", "replay", "--target-venv", "x", "--into-current").exit_code == 15
    assert invoke("env", "replay").exit_code == 15
    warn = invoke("env", "replay", "--dockerfile", "--cuda", "9.9.9", "deadbeef" * 8)
    assert "not one of the validated" in warn.output


def test_replay_prints_validates_and_writes(repo, monkeypatch):
    snap, sid = seeded(repo)
    shown = invoke("env", "replay", sid)
    assert shown.exit_code == 0 and "click==8.1.0" in shown.output and "snapshot id" in shown.output
    monkeypatch.setattr(cmd_env, "_validate_pins", lambda pins: [{"pin": p, "status": "resolvable", "detail": None} for p in pins])
    ok = invoke("env", "replay", sid, "--validate")
    assert ok.exit_code == 0 and "[resolvable]" in ok.output
    out = repo / "recipe.txt"
    assert invoke("env", "replay", sid, "--out", str(out)).exit_code == 0 and "click==8.1.0" in out.read_text()
    as_json = invoke("--output", "json", "env", "replay", sid, "--validate")
    assert json.loads(as_json.output)["data"]["validation"][0]["status"] == "resolvable"
    monkeypatch.setattr(cmd_env, "_validate_pins", lambda pins: [{"pin": p, "status": "unknown", "detail": "why"} for p in pins])
    bad = invoke("env", "replay", sid, "--validate")
    assert bad.exit_code == 15 and "(why)" in bad.output
    assert invoke("--output", "json", "env", "replay", sid, "--validate").exit_code == 15


def test_replay_execute_paths(repo, monkeypatch):
    snap, sid = seeded(repo)
    monkeypatch.setattr(cmd_env, "_resolve_pip_invocation", lambda *a: (["pip"], "somewhere"))
    calls = []
    monkeypatch.setattr(subprocess, "call", lambda cmd: calls.append(cmd) or 0)
    declined = invoke("env", "replay", sid, "--execute", input="n\n")
    assert "Aborted" in declined.output and not calls
    done = invoke("env", "replay", sid, "--execute", "-y")
    assert done.exit_code == 0 and calls == [["pip", "install", "click==8.1.0"]] and "reproduced" in done.output
    as_json = invoke("--output", "json", "env", "replay", sid, "--execute")
    assert json.loads(as_json.output)["data"]["executed"] is True
    monkeypatch.setattr(subprocess, "call", lambda cmd: 1)
    assert invoke("env", "replay", sid, "--execute", "-y").exit_code == 15


def test_replay_execute_without_pins(repo):
    snap = {"snapshot_version": 2, "python": "3.12.0", "pins": {}, "env": {}}
    sid = env_snapshot_id(snap)
    (repo / ".av" / "objects" / sid[:2]).mkdir(parents=True, exist_ok=True)
    (repo / ".av" / "objects" / sid[:2] / sid[2:]).write_text(json.dumps(snap))
    assert invoke("env", "replay", sid, "--execute", "-y").exit_code == 15
