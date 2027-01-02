"""What `av driver` prints and passes on for the commands that talk to a registry or need other hardware."""
from __future__ import annotations

import json
import types

import pytest
from click.testing import CliRunner

from av_cli.main import cli
from av_driver import api
from av_areas.system.command.driver import group as driver_group
from av_areas.system.command.driver import registry as driver_registry

ISSUER = {"name": "cluster", "issuer": "https://k8s.example"}
BINDING = {"id": "b1", "issuer": "cluster", "namespace": "ns", "service_account": "sa", "project_id": "p"}
PROFILE = {"name": "train", "project_id": "p", "refs": ["main"], "mode": "read-only"}


def run(*args, code=0):
    result = CliRunner().invoke(cli, list(args), input="y\n")
    assert result.exit_code == code, (result.output, result.exception)
    return result.output


@pytest.fixture
def registry(monkeypatch):
    sent: list[tuple] = []
    rows: dict[str, object] = {}

    def ask(command, method, path, body=None, missing="Not found."):
        sent.append((method, path, body))
        return rows.get(command, [] if command.endswith(("list", "bindings")) else {"id": "b1", "policy": None})

    monkeypatch.setattr(driver_registry, "_registry", ask)
    return types.SimpleNamespace(sent=sent, rows=rows)


def test_cluster_issuers_bindings_and_profiles(registry, tmp_path):
    keys = tmp_path / "jwks.json"
    keys.write_text('{"keys": []}', encoding="utf-8")
    assert "Added issuer cluster" in run("driver", "workload", "issuer", "add", "cluster", "--issuer", ISSUER["issuer"],
                                         "--audience", "aether-vault", "--jwks-file", str(keys))
    assert registry.sent[-1][2]["jwks"] == {"keys": []}
    broken = tmp_path / "broken.json"
    broken.write_text("{", encoding="utf-8")
    assert "cannot read" in run("driver", "workload", "issuer", "add", "c", "--issuer", "u", "--audience", "a",
                                "--jwks-file", str(broken), code=15)
    assert "There is no issuer." in run("driver", "workload", "issuer", "list")
    registry.rows["driver workload issuer list"] = [ISSUER]
    assert ISSUER["issuer"] in run("driver", "workload", "issuer", "list")
    assert "Removed issuer cluster" in run("driver", "workload", "issuer", "remove", "cluster")
    assert "may read project p" in run("driver", "workload", "bind", "--issuer", "cluster", "--namespace", "ns",
                                       "--service-account", "sa", "--project", "p", "--cache-gb", "2")
    assert registry.sent[-1][2]["limits"] == {"cache_gb": 2.0}
    assert "There is no binding." in run("driver", "workload", "bindings")
    registry.rows["driver workload bindings"] = [BINDING]
    assert "ns/sa -> p" in run("driver", "workload", "bindings")
    assert "Removed binding b1" in run("driver", "workload", "unbind", "b1")
    assert "Saved profile train" in run("driver", "workload", "profile", "set", "train", "--project", "p", "--ref", "main",
                                        "--bandwidth-mbps", "10")
    assert "There is no profile." in run("driver", "workload", "profile", "list")
    registry.rows["driver workload profile list"] = [PROFILE]
    assert "train" in run("driver", "workload", "profile", "list")
    assert "Removed profile train" in run("driver", "workload", "profile", "remove", "train")
    assert "No company rules" in run("driver", "policy")


def test_the_status_says_off_inactive_and_safe_mode():
    base = api.status()
    for phase, safe, says in (("off", False, "switched off"), ("inactive", True, "SAFE MODE: it crashed")):
        lines = driver_group._status_lines({**base, "phase": phase, "off": phase == "off",
                                          "safe_mode": {"safe": safe, "reason": "it crashed"}})
        assert any(says in line for line in lines)


def test_switching_off_can_free_the_cache(monkeypatch):
    monkeypatch.setattr(api, "switch_off", lambda: {"off": True})
    monkeypatch.setattr(api, "cache_clear", lambda: {"freed_bytes": 42})
    assert "Freed 42 bytes" in run("driver", "off", "--free-cache")


def test_hardware_names_the_cards_and_core_groups(monkeypatch):
    real = api.hardware(False)
    found = {**real, "tuned": False,
             "cards": {"cuda": {"available": True, "kernels": True, "reason": "", "devices": [{"name": "RTX"}]},
                       "hip": {"available": True, "kernels": False, "reason": "no compiler", "devices": [{"name": "Radeon"}]}},
             "topology": {**real["topology"], "groups": [[0], [1]], "cache_mb": [32, 96]}}
    monkeypatch.setattr(api, "hardware", lambda tune=False: found)
    out = run("driver", "hardware")
    assert "NVIDIA: loading and kernels work on RTX" in out and "no compiler on Radeon" in out
    assert "2 groups of cores" in out and "Not tuned yet" in out


def test_fabric_join_and_revoke_pass_their_words_on(monkeypatch):
    asked: list = []
    status = {"joined": True, "role": "member", "name": "n", "listen": "l", "copies": 2, "registry": "", "paused": False,
              "members": []}
    monkeypatch.setattr(api, "fabric_join", lambda listen, token, registry, name: asked.append((listen, token)) or status)
    monkeypatch.setattr(api, "fabric_revoke", lambda name: {"name": name})
    run("driver", "fabric", "join", "tok", "--listen", "127.0.0.1:1")
    assert asked == [("127.0.0.1:1", "tok")]
    assert "n2 is out of the group" in run("driver", "fabric", "revoke", "n2")


def test_the_kernel_module_is_shown_before_it_is_changed(monkeypatch):
    plan = {"steps": [["modprobe", "avfs_lite"]], "missing": [], "root": True}
    monkeypatch.setattr(api, "kernel_plan", lambda action, source=None: plan)
    monkeypatch.setattr(api, "kernel_run", lambda p: {"available": True, "loaded": True, "installed": True, "note": ""})
    assert "modprobe avfs_lite" in run("driver", "kernel", "install")
    assert "unloads and removes" in run("driver", "kernel", "remove")
    out = run("--output", "json", "driver", "kernel", "remove", code=15)
    assert "--yes" in json.loads(out)["error"]["message"]


def test_the_metrics_are_shown_with_the_token_once(monkeypatch):
    monkeypatch.setattr(api, "metrics", lambda listen=None, off=False: {
        "enabled": True, "listen": "127.0.0.1:9", "listening": "127.0.0.1:9", "token": "secret-once", "text": "av_up 1\n"})
    out = run("driver", "metrics", "--listen", "127.0.0.1:9")
    assert "secret-once" in out and "av_up 1" in out


def test_a_trained_pattern_can_be_told_to_a_mount(monkeypatch):
    told: list = []
    monkeypatch.setattr(api, "hint", lambda target, pattern, shards: told.append((target, pattern)) or {})
    out = run("driver", "workload", "train", "w1", "--pattern", "sequential", "--mount", "m1")
    assert told == [("m1", "sequential")] and "fetches ahead" in out
    assert "Removed w1" in run("driver", "workload", "remove", "w1")
