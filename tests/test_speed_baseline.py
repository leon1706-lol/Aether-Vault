"""scripts/speed_baseline.py: the figures a restructuring is measured against."""
from __future__ import annotations

import contextlib
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import speed_baseline  # noqa: E402


def test_commands_are_timed_and_written(tmp_path, capsys):
    out = tmp_path / "speed.json"
    assert speed_baseline.main(["--files", "3", "--runs", "1", "--out", str(out)]) == 0
    figures = json.loads(out.read_bytes())
    assert figures == json.loads(capsys.readouterr().out)
    assert set(figures["files"]["3"]) == {"add", "commit", "status", "log"}
    for measured in (figures["start"], *figures["files"]["3"].values()):
        assert measured["seconds"] > 0 and measured["peak_mb"] > 5


def test_a_failing_command_says_why(tmp_path):
    with pytest.raises(RuntimeError, match="av no-such-command"):
        speed_baseline.measure(["no-such-command"], tmp_path, speed_baseline.command_env(tmp_path))


def _web_server(port: int) -> list[str]:
    return [speed_baseline.PYTHON, "-m", "http.server", str(port), "--bind", "127.0.0.1"]


def test_a_server_is_waited_for_and_counted(tmp_path):
    port = speed_baseline._free_port()
    url = f"http://127.0.0.1:{port}/"
    with speed_baseline.serve(_web_server(port), speed_baseline.command_env(tmp_path), url) as process:
        assert speed_baseline.requests_per_second(url, 3) > 0
    assert process.poll() is not None


def test_a_server_that_never_answers(tmp_path):
    env = speed_baseline.command_env(tmp_path)
    url = f"http://127.0.0.1:{speed_baseline._free_port()}/"
    with pytest.raises(RuntimeError, match="no answer"):
        with speed_baseline.serve([speed_baseline.PYTHON, "-c", "pass"], env, url):
            pass
    with pytest.raises(RuntimeError, match="no answer"):
        with speed_baseline.serve([speed_baseline.PYTHON, "-c", "import time; time.sleep(30)"], env, url, wait=4):
            pass


def test_server_figures_and_the_option_for_them(tmp_path, monkeypatch):
    seen = {}

    @contextlib.contextmanager
    def serve(command, env, url):
        seen.update(command=command, env=env, url=url)
        yield None

    monkeypatch.setattr(speed_baseline, "serve", serve)
    monkeypatch.setattr(speed_baseline, "requests_per_second", lambda url, count: 10.0)
    monkeypatch.setattr(speed_baseline, "repository_figures", lambda files, runs, work: {})
    monkeypatch.setattr(speed_baseline, "start_figures", lambda runs, work: {})
    out = tmp_path / "speed.json"
    speed_baseline.main(["--runs", "1", "--database", "postgresql+asyncpg://db", "--redis", "redis://r", "--out", str(out)])

    assert json.loads(out.read_bytes())["requests_per_second"] == {
        "/api/health": 10.0, "/api/refs": 10.0, "/api/commits": 10.0}
    assert seen["env"]["DATABASE_URL"] == "postgresql+asyncpg://db" and seen["env"]["REDIS_URL"] == "redis://r"
    assert seen["url"].endswith("/api/health") and "uvicorn" in seen["command"]
