"""`av init` protection prompts, reconnects and every `av update` mode, with prompts and network faked."""
import json
import types

import pytest
from click.testing import CliRunner

from av_areas.vault.command import init as init_command
from av_cli import cmd_repo, docker_runtime, ui, update_check
from python.av_cli.core import load_config
from python.av_cli.main import cli


def invoke(*args, **kw):
    return CliRunner().invoke(cli, list(args), **kw)


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    monkeypatch.setattr(update_check, "USER_CONFIG_PATH", tmp_path / "user.json")
    monkeypatch.setattr(docker_runtime, "ensure_local_backend_running", lambda *a, **k: None)
    monkeypatch.setattr(update_check, "check_for_update", lambda **k: None)
    import python.av_cli.repl as repl

    monkeypatch.setattr(repl, "run_repl", lambda *a, **k: None)
    return tmp_path


def test_init_json_requires_scripted_shape(home):
    assert invoke("--output", "json", "init").exit_code == 15
    first = invoke("--output", "json", "init", "--mode", "local", "--yes", "--no-repl")
    assert json.loads(first.output)["data"]["initialized"] is True
    again = invoke("--output", "json", "init", "--mode", "local", "--yes", "--no-repl")
    assert json.loads(again.output)["data"]["reason"] == "already_initialized"


def test_init_text_reinit_reconnects_and_enters_repl(home, monkeypatch):
    assert invoke("init", "--mode", "local", "--yes", "--no-repl").exit_code == 0
    entered = []
    import python.av_cli.repl as repl

    monkeypatch.setattr(repl, "run_repl", lambda root, login_mode: entered.append(login_mode))
    result = invoke("init")
    assert "already initialized" in result.output and entered == ["local"]
    assert "already initialized" in invoke("init", "--no-repl").output


def test_init_enterprise_failed_login_falls_back_to_local(home, monkeypatch):
    import av_cli.enterprise as enterprise

    monkeypatch.setattr(enterprise, "run_enterprise_login_flow", lambda root: False)
    assert invoke("init", "--mode", "enterprise", "--yes", "--no-repl").exit_code == 0
    assert load_config(home)["login_mode"] == "local"


def test_init_warns_when_backend_cannot_start_and_offers_update(home, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("no docker")

    monkeypatch.setattr(docker_runtime, "ensure_local_backend_running", boom)
    monkeypatch.setattr(update_check, "check_for_update",
                        lambda **k: types.SimpleNamespace(is_outdated=True, current="1.0", latest="2.0"))
    result = invoke("init", "--mode", "local", "--yes")
    assert "Could not start the local backend" in result.output and "2.0 available" in result.output


def test_reconnect_existing_repo_paths(home, monkeypatch):
    seen = []
    import python.av_cli.enterprise as enterprise

    monkeypatch.setattr(enterprise, "run_enterprise_login_flow", lambda root: seen.append("ent"))
    init_command._reconnect_existing_repo(home, {"login_mode": "enterprise"})
    assert seen == ["ent"]

    def boom(*a, **k):
        raise RuntimeError("down")

    monkeypatch.setattr(docker_runtime, "ensure_local_backend_running", boom)
    result = CliRunner().invoke(click_cmd(lambda: init_command._reconnect_existing_repo(home, {})), [])
    assert "Could not reach the local backend" in result.output


def click_cmd(fn):
    import click

    @click.command()
    def c():
        fn()

    return c


class Prompts:
    def __init__(self, interactive=True, mode="protected", source="generate", token="tok"):
        self.interactive, self.mode, self.source, self.token = interactive, mode, source, token


@pytest.fixture
def prompts(monkeypatch):
    p = Prompts()
    monkeypatch.setattr(ui, "is_interactive", lambda: p.interactive)
    monkeypatch.setattr(ui, "select_protection_mode", lambda: p.mode)
    monkeypatch.setattr(ui, "select_token_source", lambda: p.source)
    monkeypatch.setattr(ui, "prompt_for_existing_token", lambda: p.token)
    monkeypatch.setattr(init_command, "generate_and_apply_token", lambda root: "generated-token")
    return p


def runner_for(home, **kw):
    import click

    @click.command()
    def c():
        out = init_command._handle_init_protection_choice(home, kw.get("yes", False), kw.get("protected", False), kw.get("join"))
        click.echo(json.dumps(out))

    return c


def choose(home, mode="text", **kw):
    from python.av_cli import core

    core.set_output_mode(mode)
    try:
        return CliRunner().invoke(runner_for(home, **kw), [])
    finally:
        core.set_output_mode("text")


def test_protection_choice_generated_and_anonymous(home, prompts):
    assert invoke("init", "--mode", "local", "--yes", "--no-repl").exit_code == 0
    assert json.loads(choose(home, "json", protected=True).output)["token"] == "generated-token"
    assert "Token set: generated-token" in choose(home, protected=True).output
    assert json.loads(choose(home, "json", yes=True).output) == {"protection": "anonymous"}
    prompts.mode = "anonymous"
    assert choose(home).output.strip() == "null"


def test_protection_choice_existing_token_outcomes(home, prompts, monkeypatch):
    assert invoke("init", "--mode", "local", "--yes", "--no-repl").exit_code == 0
    prompts.source, prompts.token = "existing", ""
    assert json.loads(choose(home, "json").output)["reason"] == "no_token_entered"
    assert "No token entered" in choose(home).output

    import python.av_engine.client as client_mod

    class Cli:
        def __init__(self, *a, **k):
            pass

        up, rejected = True, False

        def server_available(self):
            return Cli.up

        def fetch_all_refs(self):
            if Cli.rejected:
                raise client_mod.AuthenticationError("no")

    monkeypatch.setattr(client_mod, "VaultClient", Cli)
    Cli.rejected = True
    assert json.loads(choose(home, "json", join="t").output)["reason"] == "token_rejected"
    assert "rejected" in choose(home, join="t").output
    Cli.rejected, Cli.up = False, False
    out = json.loads(choose(home, "json", join="t").output)
    assert out["server_verified"] is False
    assert "saved anyway" in choose(home, join="t").output
    Cli.up = True
    assert json.loads(choose(home, "json", join="t").output)["server_verified"] is True
    assert "Token saved" in choose(home, join="t").output
    assert load_config(home)["remote_api_token"] == "t"


# ---- av update ---------------------------------------------------------------

def result(outdated=True):
    return types.SimpleNamespace(is_outdated=outdated, current="1.0.0", latest="2.0.0")


def test_update_auto_update_and_versions(home, monkeypatch):
    assert "enabled" in invoke("update", "--enable-auto-update").output
    assert "disabled" in invoke("update", "--disable-auto-update").output
    assert json.loads(invoke("--output", "json", "update", "--enable-auto-update").output)["data"]["auto_update"] is True
    monkeypatch.setattr(update_check, "list_versions", lambda: ["2.0.0", cmd_repo.__version__])
    listed = invoke("update", "--list-versions")
    assert "(installed)" in listed.output and "pip install" in listed.output
    assert json.loads(invoke("--output", "json", "update", "--list-versions").output)["data"]["versions"]
    monkeypatch.setattr(update_check, "list_versions", lambda: None)
    assert "Could not reach PyPI" in invoke("update", "--list-versions").output
    assert invoke("--output", "json", "update", "--list-versions").exit_code == 13


def test_update_check_and_upgrade(home, monkeypatch):
    import subprocess

    ran = []
    monkeypatch.setattr(subprocess, "run", lambda cmd, **k: ran.append(cmd))
    monkeypatch.setattr(update_check, "check_for_update", lambda **k: None)
    assert "Could not reach PyPI" in invoke("update").output
    assert invoke("--output", "json", "update").exit_code == 13
    monkeypatch.setattr(update_check, "check_for_update", lambda **k: result(False))
    assert "up to date" in invoke("update").output
    assert json.loads(invoke("--output", "json", "update").output)["data"]["is_outdated"] is False
    monkeypatch.setattr(update_check, "check_for_update", lambda **k: result())
    assert invoke("update", "--check").exit_code == 0 and not ran
    assert json.loads(invoke("--output", "json", "update", "--check").output)["data"]["upgraded"] is False
    assert invoke("--output", "json", "update").exit_code == 15
    assert invoke("update", input="y\n").exit_code == 0 and ran
    assert json.loads(invoke("--output", "json", "update", "--yes").output)["data"]["upgraded"] is True
    assert invoke("update", input="n\n").exit_code == 0
    declined = invoke("--output", "json", "update", "--yes")
    assert declined.exit_code == 0


def test_update_docker_paths(home, monkeypatch):
    def checked(updated, ok=True):
        return types.SimpleNamespace(checked=ok, updated=updated, message="msg", old_image_ids=["i"])

    restarted, removed = [], []
    monkeypatch.setattr(docker_runtime, "resolve_compose_file", lambda root: ("compose.yml", False))
    monkeypatch.setattr(docker_runtime, "restart_service", lambda f, s: restarted.append(s))
    monkeypatch.setattr(docker_runtime, "remove_old_images", lambda ids: removed.append(ids))
    assert invoke("--output", "json", "update", "--docker").exit_code == 15

    monkeypatch.setattr(docker_runtime, "check_for_docker_update", lambda root: checked(False, ok=False))
    assert "msg" in invoke("update", "--docker").output
    assert json.loads(invoke("--output", "json", "update", "--docker", "--yes").output)["data"]["docker_checked"] is False

    monkeypatch.setattr(docker_runtime, "check_for_docker_update", lambda root: checked(False))
    assert invoke("update", "--docker").exit_code == 0
    assert json.loads(invoke("--output", "json", "update", "--docker", "--yes").output)["data"]["docker_updated"] is False

    monkeypatch.setattr(docker_runtime, "check_for_docker_update", lambda root: checked(True))
    assert "restarted" in invoke("update", "--docker", "--yes").output
    assert restarted and removed
    assert json.loads(invoke("--output", "json", "update", "--docker", "--yes").output)["data"]["restarted"] is True
    assert "restarted" in invoke("update", "--docker", input="y\n").output
    declined = invoke("update", "--docker", input="n\n")
    assert declined.exit_code == 0


def test_the_local_servers_token_is_in_the_env_file_beside_the_compose_file(tmp_path, monkeypatch):
    from av_cli.local_server import LocalServer

    seen = []
    monkeypatch.setattr(docker_runtime, "resolve_compose_file", lambda root: (tmp_path / "docker-compose.yml", False))
    monkeypatch.setattr(docker_runtime, "read_env_token", lambda compose, key: seen.append((compose.name, key)) or "t")
    monkeypatch.setattr(docker_runtime, "write_env_token", lambda compose, value, key: seen.append((value, key)))
    server = LocalServer()
    assert server.read("K") == "t"
    server.write("v", "K")
    assert seen == [("docker-compose.yml", "K"), ("v", "K")]
