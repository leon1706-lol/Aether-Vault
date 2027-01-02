import json
import subprocess
import urllib.error
from types import SimpleNamespace

import pytest
from click.testing import CliRunner

from python.av_areas.system.service import backend
from python.av_cli.main import cli


class Done:
    def __init__(self, code=0):
        self.returncode = code


@pytest.fixture
def settings(tmp_path):
    return tmp_path / "desktop.json"


def COMPOSE():
    """The compose file as `av backend` names it."""
    from python.av_cli import docker_runtime
    from python.av_cli import main as root

    return docker_runtime.resolve_compose_file(root._find_source_root())[0]


def test_autostart_defaults_on_and_survives_a_bad_file(settings):
    assert backend.autostart_enabled(settings) is True
    settings.write_text("not json")
    assert backend.autostart_enabled(settings) is True
    settings.write_text("[1]")
    assert backend.autostart_enabled(settings) is True


def test_set_autostart_keeps_other_keys_and_replaces_a_broken_file(settings):
    settings.write_text(json.dumps({"other": 1}))
    backend.set_autostart(False, settings)
    assert json.loads(settings.read_text()) == {"other": 1, "autostart_backend": False}
    assert backend.autostart_enabled(settings) is False
    settings.write_text("[1]")
    backend.set_autostart(True, settings)
    assert json.loads(settings.read_text()) == {"autostart_backend": True}
    settings.write_text("garbage")
    backend.set_autostart(False, settings)
    assert backend.autostart_enabled(settings) is False


def test_healthy_reflects_the_http_answer(monkeypatch):
    class Response:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr("urllib.request.urlopen", lambda url, timeout: Response())
    assert backend.healthy() is True
    monkeypatch.setattr("urllib.request.urlopen", lambda url, timeout: (_ for _ in ()).throw(urllib.error.URLError("down")))
    assert backend.healthy() is False


def test_docker_helpers_treat_missing_docker_and_timeouts_as_unavailable(monkeypatch):
    monkeypatch.setattr(backend.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(OSError("no docker")))
    assert backend._docker(["info"], 1) is None and backend.docker_ready() is False
    monkeypatch.setattr(backend.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(subprocess.TimeoutExpired("docker", 1)))
    assert backend._docker(["info"], 1) is None
    monkeypatch.setattr(backend.subprocess, "run", lambda *a, **k: Done(0))
    assert backend.docker_ready() is True
    monkeypatch.setattr(backend.subprocess, "run", lambda *a, **k: Done(1))
    assert backend.docker_ready() is False


def test_start_paths(monkeypatch):
    monkeypatch.setattr(backend, "_wait_healthy", lambda: True)
    monkeypatch.setattr(backend, "healthy", lambda *a, **k: True)
    assert backend.start(COMPOSE)["already_running"] is True

    monkeypatch.setattr(backend, "healthy", lambda *a, **k: False)
    monkeypatch.setattr(backend, "docker_ready", lambda: False)
    assert "Docker" in backend.start(COMPOSE)["message"]

    monkeypatch.setattr(backend, "docker_ready", lambda: True)
    calls = []
    monkeypatch.setattr(backend, "_docker", lambda args, timeout: calls.append(args[0]) or Done(0))
    assert backend.start(COMPOSE) == {"started": True, "already_running": False, "message": "backend started"}
    assert calls == ["start"]

    monkeypatch.setattr(backend, "_wait_healthy", lambda: False)
    assert backend.start(COMPOSE)["started"] is False


def test_start_creates_the_stack_when_the_containers_do_not_exist(monkeypatch, tmp_path):
    from python.av_cli import docker_runtime
    from python.av_cli import main as root

    monkeypatch.setattr(backend, "healthy", lambda *a, **k: False)
    monkeypatch.setattr(backend, "docker_ready", lambda: True)
    monkeypatch.setattr(backend, "_wait_healthy", lambda: True)
    monkeypatch.setattr(root, "_find_source_root", lambda: tmp_path)
    monkeypatch.setattr(docker_runtime, "resolve_compose_file", lambda root_path: (tmp_path / "compose.yml", True))
    seen = []

    def fake(args, timeout):
        seen.append(args[0])
        return Done(1 if args[0] == "start" else 0)

    monkeypatch.setattr(backend, "_docker", fake)
    assert backend.start(COMPOSE)["started"] is True and seen == ["start", "compose"]
    monkeypatch.setattr(backend, "_docker", lambda args, timeout: Done(1))
    assert "could not start" in backend.start(COMPOSE)["message"]


def test_wait_healthy_polls_until_the_api_answers(monkeypatch):
    answers = iter([False, False, True])
    monkeypatch.setattr(backend, "healthy", lambda *a, **k: next(answers))
    monkeypatch.setattr("time.sleep", lambda s: None)
    assert backend._wait_healthy(attempts=5, interval=0) is True
    monkeypatch.setattr(backend, "healthy", lambda *a, **k: False)
    assert backend._wait_healthy(attempts=2, interval=0) is False


def test_stop_reports_both_outcomes(monkeypatch):
    monkeypatch.setattr(backend, "_docker", lambda args, timeout: Done(0))
    assert backend.stop()["stopped"] is True
    monkeypatch.setattr(backend, "_docker", lambda args, timeout: None)
    assert backend.stop()["stopped"] is False


def test_status_collects_everything(monkeypatch, settings):
    monkeypatch.setattr(backend, "SETTINGS_PATH", settings)
    monkeypatch.setattr(backend, "healthy", lambda *a, **k: True)
    monkeypatch.setattr(backend, "docker_ready", lambda: False)
    assert backend.status() == {"running": True, "docker": False, "autostart": True, "url": "http://localhost:8000"}


# -- the command ------------------------------------------------------------------------------

def run(*args):
    return CliRunner().invoke(cli, list(args))


def test_cli_status_and_autostart_in_text_and_json(monkeypatch, settings):
    monkeypatch.setattr(backend, "SETTINGS_PATH", settings)
    monkeypatch.setattr(backend, "healthy", lambda *a, **k: False)
    monkeypatch.setattr(backend, "docker_ready", lambda: True)
    text = run("backend", "status")
    assert text.exit_code == 0 and "backend: stopped" in text.output and "auto-start: on" in text.output
    monkeypatch.setattr(backend, "healthy", lambda *a, **k: True)
    assert "backend: running" in run("backend", "status").output
    assert json.loads(run("--output", "json", "backend", "status").output)["data"]["running"] is True

    assert json.loads(run("--output", "json", "backend", "autostart", "off").output)["data"] == {"autostart": False}
    assert "auto-start: off" in run("backend", "autostart").output
    assert "auto-start: on" in run("backend", "autostart", "on").output


def test_cli_start_and_stop_report_failures_with_the_validation_exit_code(monkeypatch):
    monkeypatch.setattr(backend, "start", lambda compose_file: {"started": True, "already_running": False, "message": "backend started"})
    assert "backend started" in run("backend", "start").output
    monkeypatch.setattr(backend, "start", lambda compose_file: {"started": False, "already_running": False, "message": "Docker is not installed or not running"})
    failed = run("--output", "json", "backend", "start")
    assert failed.exit_code == 15 and json.loads(failed.output)["error"]["code"] == "validation"
    monkeypatch.setattr(backend, "stop", lambda: {"stopped": True, "message": "backend stopped"})
    assert "backend stopped" in run("backend", "stop").output
    monkeypatch.setattr(backend, "stop", lambda: {"stopped": False, "message": "could not stop"})
    assert run("backend", "stop").exit_code == 15


# --- one service at a time ------------------------------------------------------------------------

class Fake:
    """Docker with a set of running containers."""

    def __init__(self, monkeypatch, running=(), fail=()):
        self.calls, self.up, self.fail = [], set(running), set(fail)
        monkeypatch.setattr(backend, "_docker", self)
        monkeypatch.setattr(backend, "healthy", lambda *a, **k: True)
        monkeypatch.setattr(backend, "_wait_healthy", lambda: "health" not in self.fail)

    def __call__(self, args, timeout):
        self.calls.append(args)
        verb = args[0]
        if verb in self.fail:
            return SimpleNamespace(returncode=1, stdout="", stderr="")
        out = ""
        if verb == "start":
            self.up.update(args[1:])
        elif verb == "stop":
            self.up.difference_update(args[1:])
        elif verb == "inspect":
            out = "true\n" if args[-1] in self.up else "false\n"
        elif verb == "logs":
            out = f"line of {args[-1]}\n"
        return SimpleNamespace(returncode=0, stdout=out, stderr="")


def test_each_service_has_its_own_switch(monkeypatch):
    docker = Fake(monkeypatch)
    assert backend.start_service("engine", COMPOSE)["ok"]
    assert docker.up == {"aether-vault-db", "aether-vault-redis", "aether-vault-engine"}
    assert backend.needed_by_engine("redis") and not backend.needed_by_engine("engine")
    assert backend.stop_service("redis")["ok"] and "aether-vault-redis" not in docker.up
    assert backend.services()["redis"] == {"container": "aether-vault-redis", "running": False}
    assert backend.restart_service("postgres", COMPOSE)["message"] == "postgres restarted"
    assert backend.logs("postgres")["logs"] == {"postgres": "line of aether-vault-db"}
    assert set(backend.logs("all")["logs"]) == {"postgres", "redis", "engine"}
    assert not any(call[0] in ("rm", "down") for call in docker.calls)


def test_a_service_that_fails_is_reported(monkeypatch, tmp_path):
    (tmp_path / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8")
    from python.av_cli import main

    monkeypatch.setattr(main, "_find_source_root", lambda: tmp_path)
    Fake(monkeypatch, fail=["start"])
    assert backend.start_service("redis", COMPOSE)["ok"]  # created from the compose file instead
    Fake(monkeypatch, fail=["start", "compose"])
    assert "could not start redis" in backend.start_service("redis", COMPOSE)["message"]
    Fake(monkeypatch, fail=["health"])
    assert "did not answer" in backend.start_service("engine", COMPOSE)["message"]
    Fake(monkeypatch, fail=["stop"])
    assert not backend.stop_service("redis")["ok"] and not backend.restart_service("redis", COMPOSE)["ok"]
    Fake(monkeypatch, fail=["logs"])
    assert not backend.logs("engine")["ok"]
    Fake(monkeypatch, fail=["info"])
    assert "Docker" in backend.start_service("redis", COMPOSE)["message"]


def test_cli_stopping_the_database_under_a_running_engine_needs_a_yes(monkeypatch, settings):
    docker = Fake(monkeypatch, running=["aether-vault-db", "aether-vault-redis", "aether-vault-engine"])
    refused = run("--output", "json", "backend", "stop", "postgres")
    assert refused.exit_code == 15 and json.loads(refused.output)["error"]["data"]["reason"] == "engine_running"
    assert run("--output", "json", "backend", "restart", "redis").exit_code == 15
    assert "aether-vault-db" in docker.up
    assert run("backend", "stop", "postgres", "--force").exit_code == 0 and "aether-vault-db" not in docker.up
    assert CliRunner().invoke(cli, ["backend", "stop", "redis"], input="n\n").exit_code == 1
    assert CliRunner().invoke(cli, ["backend", "stop", "redis"], input="y\n").exit_code == 0
    assert run("backend", "start", "engine").exit_code == 0 and len(docker.up) == 3
    assert run("backend", "restart", "engine").exit_code == 0
    assert "engine: running" in run("backend", "status").output
    one = json.loads(run("--output", "json", "backend", "status", "redis").output)["data"]["services"]
    assert list(one) == ["redis"]
    assert "--- redis" in run("backend", "logs", "redis").output
    assert json.loads(run("--output", "json", "backend", "logs").output)["data"]["ok"]
    docker.fail.add("logs")
    assert run("backend", "logs").exit_code == 15
    docker.fail.add("stop")
    assert run("backend", "stop", "engine").exit_code == 15
