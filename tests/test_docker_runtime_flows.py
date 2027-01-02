"""docker_runtime: every subprocess outcome and the onboarding orchestration, with docker faked."""
import urllib.request
import subprocess
import types
import urllib.error

import pytest

from python.av_cli import docker_runtime as dr


def done(rc=0, out=""):
    return subprocess.CompletedProcess([], rc, stdout=out, stderr="")


def raising(exc):
    def run(*a, **k):
        raise exc

    return run


@pytest.fixture
def quiet(monkeypatch):
    steps = []
    monkeypatch.setattr(dr.ui, "print_step", lambda msg, status="info": steps.append((status, msg)))
    return steps


def test_docker_check_states(monkeypatch):
    monkeypatch.setattr(subprocess, "run", raising(FileNotFoundError()))
    assert dr.check_docker_running() == dr.DockerCheckResult.NOT_INSTALLED
    monkeypatch.setattr(subprocess, "run", raising(subprocess.TimeoutExpired("d", 1)))
    assert dr.check_docker_running() == dr.DockerCheckResult.TIMEOUT
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: done(1))
    assert dr.check_docker_running() == dr.DockerCheckResult.NOT_RUNNING
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: done(0))
    assert dr.check_docker_running() == dr.DockerCheckResult.RUNNING


def test_health_and_image_probes(monkeypatch):
    for exc in (FileNotFoundError(), subprocess.TimeoutExpired("d", 1)):
        monkeypatch.setattr(subprocess, "run", raising(exc))
        assert dr.get_container_health("c") is None
        assert dr.image_exists("i") is False
        assert dr._image_id("i") == ""
        assert dr.restart_service(dr.Path("c.yml"), "s") is False
        assert dr.pull_latest_image(dr.Path("c.yml"), "s", "i") == (False, None)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: done(1))
    assert dr.get_container_health("c") is None and dr._image_id("i") == "" and dr.image_exists("i") is False
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: done(0, " healthy \n"))
    assert dr.get_container_health("c") == "healthy" and dr.image_exists("i") and dr._image_id("i") == "healthy"
    assert dr.restart_service(dr.Path("c.yml"), "s") is True


def test_pull_latest_image_detects_change(monkeypatch):
    ids = iter(["old", "new"])

    def run(cmd, **k):
        return done(0, next(ids)) if "images" in cmd else done(0)

    monkeypatch.setattr(subprocess, "run", run)
    assert dr.pull_latest_image(dr.Path("c.yml"), "s", "i") == (True, "old")
    ids = iter(["", "fresh"])
    monkeypatch.setattr(subprocess, "run", lambda cmd, **k: done(0, next(ids)) if "images" in cmd else done(0))
    assert dr.pull_latest_image(dr.Path("c.yml"), "s", "i") == (True, None)
    ids = iter(["same", "same"])
    monkeypatch.setattr(subprocess, "run", lambda cmd, **k: done(0, next(ids)) if "images" in cmd else done(0))
    assert dr.pull_latest_image(dr.Path("c.yml"), "s", "i") == (False, None)


def test_start_services_outcomes(tmp_path, monkeypatch, quiet):
    compose = tmp_path / "docker-compose.yml"
    assert dr.start_services(compose, ["a"]) is False
    compose.write_text("services: {}")
    seen = []
    monkeypatch.setattr(subprocess, "run", lambda cmd, **k: seen.append(cmd) or done(0))
    assert dr.start_services(compose, ["a"], rebuild=True, detached=False) is True
    assert "--build" in seen[0] and "-d" not in seen[0]
    assert dr.start_services(compose, ["a"]) is True and "-d" in seen[1]
    monkeypatch.setattr(subprocess, "run", raising(subprocess.TimeoutExpired("d", 1)))
    assert dr.start_services(compose, ["a"]) is False
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: done(1))
    assert dr.start_services(compose, ["a"]) is False


def test_wait_for_http_ready(monkeypatch):
    monkeypatch.setattr(dr.time, "sleep", lambda s: None)
    monkeypatch.setattr(dr.ui, "console", types.SimpleNamespace(print=lambda *a, **k: None))
    answers = iter([urllib.error.URLError("no"), OSError("no"), None])

    def urlopen(url, timeout):
        a = next(answers)
        if a:
            raise a

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    assert dr.wait_for_http_ready("http://x") is True
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: (_ for _ in ()).throw(OSError()))
    assert dr.wait_for_http_ready("http://x", attempts=2) is False


class Env:
    state = dr.DockerCheckResult.RUNNING
    health = None
    image = True
    interactive = True
    start = True
    ready = True
    answer = True


@pytest.fixture
def env(monkeypatch, quiet, tmp_path):
    e = Env()
    monkeypatch.setattr(dr, "resolve_compose_file", lambda root: (tmp_path / "c.yml", False))
    monkeypatch.setattr(dr, "check_docker_running", lambda: e.state)
    monkeypatch.setattr(dr, "get_container_health", lambda name: e.health)
    monkeypatch.setattr(dr, "image_exists", lambda name: e.image)
    monkeypatch.setattr(dr.ui, "is_interactive", lambda: e.interactive)
    monkeypatch.setattr(dr, "start_services", lambda *a, **k: e.start)
    monkeypatch.setattr(dr, "wait_for_http_ready", lambda url: e.ready)
    opened = []
    monkeypatch.setattr(dr, "_open_browser", lambda url, token=None: opened.append((url, token)))
    e.opened = opened
    import questionary

    monkeypatch.setattr(questionary, "confirm", lambda msg, default=False: types.SimpleNamespace(ask=lambda: e.answer))
    return e


def run_it(tmp_path, **kw):
    return dr.ensure_local_backend_running(tmp_path, open_browser=kw.pop("open_browser", False), **kw)


def test_onboarding_docker_states(env, tmp_path):
    for state in (dr.DockerCheckResult.NOT_INSTALLED, dr.DockerCheckResult.NOT_RUNNING, dr.DockerCheckResult.TIMEOUT):
        env.state = state
        assert run_it(tmp_path).success is False


def test_onboarding_already_healthy_opens_browser(env, tmp_path):
    env.health = "healthy"
    result = run_it(tmp_path, open_browser=True, api_token="t")
    assert result.already_running and env.opened == [("http://localhost:3000", "t")]
    assert run_it(tmp_path).already_running is True


def test_onboarding_missing_image_paths(env, tmp_path):
    env.image, env.interactive = False, False
    assert run_it(tmp_path).success is False
    env.interactive, env.answer = True, False
    assert run_it(tmp_path).success is False
    env.answer = True
    assert run_it(tmp_path).success is True


def test_onboarding_start_failure_and_slow_backend(env, tmp_path):
    env.start = False
    assert run_it(tmp_path).success is False
    env.start, env.ready = True, False
    result = run_it(tmp_path, open_browser=True, rebuild=True)
    assert result.success and not result.already_running and env.opened


def test_open_browser_url_and_failure(monkeypatch, quiet):
    opened = []
    monkeypatch.setattr(dr.webbrowser, "open", lambda url: opened.append(url))
    monkeypatch.setattr(dr, "_handoff_code", lambda api, token: f"c-{token}")
    dr._open_browser("http://x", "a b")
    dr._open_browser("http://x?y=1", "t")
    assert opened == ["http://x#handoff=c-a%20b", "http://x?y=1#handoff=c-t"]
    monkeypatch.setattr(dr.webbrowser, "open", raising(RuntimeError("no display")))
    dr._open_browser("http://x")
    assert any("Could not open browser" in m for _, m in quiet)
