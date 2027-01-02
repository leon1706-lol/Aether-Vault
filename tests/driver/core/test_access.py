"""Agents get nothing until a rule allows it, a deny wins, and the runtime applies the rules to what an agent asks."""
from __future__ import annotations

import json

import pytest
from click.testing import CliRunner

from av_cli import main
from av_driver import api
from av_driver.core import ipc, runtime
from av_driver.errors import DriverError
from av_driver.fs.manager import MountManager
from av_driver.rules import agents
from av_driver.security import access
from av_sdk import storage
from tests.driver.filesystem.test_manager import FakeAdapter, home, repo, spec  # noqa: F401


def test_agents_tokens_and_rules(home, monkeypatch):  # noqa: F811
    made = access.create("trainer")
    assert made["token"].startswith(access.PREFIX) and made["token"] not in access.path().read_text()
    assert access.who(made["token"]) == "trainer" and access.who("avd_agent_wrong") is None
    old = access.create("old", expires_days=1e-9)
    assert access.who(old["token"]) is None and [a["expired"] for a in access.listing()] == [True, False]
    for bad in (lambda: access.create("trainer"), lambda: access.create("../x"), lambda: access.set_rule("nobody", "*", True),
                lambda: access.set_rule("trainer", "*", True, "root"), lambda: access.set_rule("trainer", "", True),
                lambda: access.revoke("nobody")):
        with pytest.raises(DriverError):
            bad()
    assert not access.allowed("trainer", ["train"], agents.READ)
    access.set_rule("trainer", "train*", True, "overlay")
    access.set_rule("trainer", "team=vision", False)
    access.set_rule("trainer", "train*", True, "overlay")  # said twice, kept once
    assert len(access.rules()) == 2
    assert access.allowed("trainer", ["train-v3"], agents.OVERLAY) and not access.allowed("trainer", ["train-v3"], agents.COMMIT)
    assert not access.allowed("trainer", ["train-v3", "team=vision"], agents.READ) and not access.allowed(None, ["train"], 0)
    assert access.require(made["token"], ["train-v3"], agents.READ, "diff") == "trainer"
    with pytest.raises(DriverError, match="may not commit"):
        access.require(made["token"], ["", "train-v3"], agents.COMMIT, "commit")
    with pytest.raises(DriverError, match="frozen"):
        access.require(made["token"], ["train-v3"], agents.OVERLAY, "mount", frozen=True)
    with pytest.raises(DriverError, match="not valid"):
        access.require("nope", ["train-v3"], agents.READ, "mount")
    logged = [json.loads(line) for line in access.audit_path().read_text().splitlines()]
    assert [r["agent"] for r in logged] == ["trainer", "trainer", None] and made["token"] not in access.audit_path().read_text()
    monkeypatch.setenv(access.TOKEN_ENV, made["token"])
    for forbidden in (lambda: access.create("x"), lambda: access.revoke("trainer"), lambda: access.set_rule("trainer", "*", True)):
        with pytest.raises(DriverError, match="cannot change who"):
            forbidden()
    monkeypatch.delenv(access.TOKEN_ENV)
    access.revoke("trainer")
    assert access.rules() == [] and access.who(made["token"]) is None
    access.path().write_text("{")
    with pytest.raises(DriverError, match="cannot be read"):
        access.rules()
    access.path().write_text('{"version": 9}')
    with pytest.raises(DriverError, match="newer"):
        access.rules()


def test_the_runtime_applies_the_rules_to_what_an_agent_asks(home, repo, monkeypatch):  # noqa: F811
    served = runtime.Runtime()
    served.manager = MountManager(FakeAdapter(), wait=5)
    token = access.create("trainer")["token"]
    access.set_rule("trainer", "train", True, "read-only")
    access.set_rule("trainer", "work", True, "overlay")
    access.set_rule("trainer", "eval-frozen", False)

    def ask(method, **params):
        cut = served.gate(method, params, token)
        return cut(served.methods()[method].handler(params))

    assert served.gate("ping", {}, token)({"pong": True}) == {"pong": True}
    wanted = spec(home, repo, "train")
    params = {**wanted, "repo": wanted["repo"]}
    served.gate("mount", params, token)
    with pytest.raises(DriverError, match="may not mount train"):
        served.gate("mount", {**params, "mode": "overlay"}, token)
    served.manager.mount(wanted)
    served.manager.mount(spec(home, repo, "eval-frozen"))
    served.manager.mount(spec(home, repo, "work", mode="overlay"))
    assert sorted(m["name"] for m in ask("mounts")["mounts"]) == ["train", "work"]
    assert ask("provenance", target="train", file="a.txt")["file"] == "a.txt"
    for method, params in (("provenance", {"target": "eval-frozen", "file": "a.txt"}), ("commit", {"target": "work", "message": "m"}),
                           ("discard", {"target": "train"}), ("unmount", {"target": "eval-frozen"})):
        with pytest.raises(DriverError, match="may not"):
            served.gate(method, params, token)
    served.gate("discard", {"target": "work"}, token)
    monkeypatch.setattr(storage.Repository, "frozen", lambda self: (True, "stop"))
    with pytest.raises(DriverError, match="frozen"):
        served.gate("discard", {"target": "work"}, token)
    served.gate("diff", {"target": "work"}, token)  # reading goes on
    with pytest.raises(DriverError, match="not valid"):
        served.gate("mounts", {}, "avd_agent_wrong")
    served.manager.unmount_all()


def test_the_token_travels_with_the_request_and_methods_for_people_stay_closed(home, monkeypatch):  # noqa: F811
    import secrets
    import threading

    secret = secrets.token_bytes(32)
    calls = []

    def gate(method, params, token):
        calls.append((method, dict(params), token))
        return lambda result: {"cut": result}

    methods = {"open": ipc.Method(lambda p: p, agents=True), "closed": ipc.Method(lambda p: p)}
    server = ipc.Server(methods, secret, gate=gate)
    ipc.write_endpoint(server.address, 1, "1")
    monkeypatch.setattr(ipc, "load_secret", lambda: secret)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        monkeypatch.setenv(access.TOKEN_ENV, "t0ken")
        with ipc.Client() as client:
            assert client.call("open", {"a": 1}) == {"cut": {"a": 1}} and calls == [("open", {"a": 1}, "t0ken")]
            with pytest.raises(DriverError, match="may not call closed"):
                client.call("closed")
        monkeypatch.delenv(access.TOKEN_ENV)
        with ipc.Client() as client:
            assert client.call("closed", {"a": 2}) == {"a": 2}
    finally:
        server.shutdown()
        server.server_close()


def test_an_agent_reads_addresses_only_where_a_rule_says(home, repo, monkeypatch):  # noqa: F811
    api.enable(None)
    token = access.create("reader")["token"]
    url = f"av://{repo.name}@main/a.txt"
    monkeypatch.setenv(access.TOKEN_ENV, token)
    with pytest.raises(DriverError, match="may not open"):
        api.open_address(url, repo=str(repo))
    monkeypatch.delenv(access.TOKEN_ENV)
    access.set_rule("reader", "av://*", True, "read-only")
    monkeypatch.setenv(access.TOKEN_ENV, token)
    opened = api.open_address(url, repo=str(repo))
    assert opened.read() == b"alpha\n"
    opened.close()


def test_agent_and_access_commands(home):  # noqa: F811
    api.enable(None)

    def av(*args, code=0):
        result = CliRunner().invoke(main.cli, ["--output", "json", "driver", *args])
        assert result.exit_code == code, (result.output, result.exception)
        return json.loads(result.output)

    assert av("access", "list")["data"]["rules"] == [] and av("agent", "list")["data"]["agents"] == []
    token = av("agent", "create", "ci", "--expires-days", "1")["data"]["token"]
    assert av("access", "allow", "ci", "--mount", "train", "--mode", "read-only")["data"]["allow"] is True
    assert av("access", "deny", "ci", "--mount", "eval")["data"]["mode"] is None
    assert len(av("access", "list")["data"]["rules"]) == 2 and av("agent", "list")["data"]["agents"][0]["name"] == "ci"
    text = CliRunner().invoke(main.cli, ["driver", "access", "list"]).output
    assert "allow ci" in text and "every mode" in text
    assert "shown only now" in CliRunner().invoke(main.cli, ["driver", "agent", "create", "two"]).output
    assert "active" in CliRunner().invoke(main.cli, ["driver", "agent", "list"]).output
    assert token.startswith("avd_agent_")
    av("agent", "revoke", "ci")
    assert av("access", "list")["data"]["rules"] == []


def test_an_agent_of_an_improver_writes_only_where_its_tool_manifest_allows(home, repo, tmp_path_factory):  # noqa: F811
    from av_areas.agents.service.manifest import save_manifest

    out = tmp_path_factory.mktemp("mounts")
    made = access.create("builder", improver="imp-1")
    access.set_rule("builder", "work", True, "overlay")
    served = runtime.Runtime()
    served.manager = MountManager(FakeAdapter(), wait=5)
    params = {"mode": "overlay", "name": "work", "path": str(out / "m"), "repo": {"kind": "local", "root": str(repo)}}
    with pytest.raises(DriverError, match="tool manifest of improver 'imp-1'"):
        served.gate("mount", params, made["token"])
    save_manifest(repo, "imp-1", {"writable_paths": [str(out / "*")]})
    served.gate("mount", params, made["token"])
    served.gate("mount", {**params, "mode": "read-only", "path": str(repo.parent / "elsewhere")}, made["token"])
