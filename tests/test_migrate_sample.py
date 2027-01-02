"""examples/migrate-sample: `av migrate` brings the sample over with its history, data and weights."""
import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from _isolated_env import point_at_dead_registry, subprocess_env

SAMPLE = Path(__file__).resolve().parents[1] / "examples" / "migrate-sample"
pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="needs git")


def make_sample():
    spec = importlib.util.spec_from_file_location("_ms_make_sample", SAMPLE / "make_sample.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def av(cwd, env, *args):
    done = subprocess.run([sys.executable, "-m", "av_cli.main", "--output", "json", *args], cwd=cwd, env=env,
                          capture_output=True, text=True, encoding="utf-8", stdin=subprocess.DEVNULL)
    return done.returncode, json.loads(done.stdout)


def test_the_sample_comes_over_with_history_data_and_weights(tmp_path):
    make_sample().build(tmp_path / "sample")
    env = subprocess_env(tmp_path / "home")
    code, moved = av(tmp_path, env, "migrate", str(tmp_path / "sample"), "--into", str(tmp_path / "moved"), "--yes")
    assert code == 0 and moved["data"]["state"] == "finalised" and moved["data"]["commits"] == 2, moved
    point_at_dead_registry(tmp_path / "moved")
    _, log = av(tmp_path / "moved", env, "log")
    assert "change the training code" in json.dumps(log)
    done = subprocess.run([sys.executable, "-m", "av_cli.main", "checkout", "main"], cwd=tmp_path / "moved", env=env,
                          capture_output=True, stdin=subprocess.DEVNULL)
    assert done.returncode == 0, done.stderr
    assert (tmp_path / "moved" / "model.bin").stat().st_size == 256 * 1024
    assert (tmp_path / "moved" / "data" / "train.csv").is_file()


def test_the_output_says_how_to_get_the_files(tmp_path):
    make_sample().build(tmp_path / "sample")
    env = subprocess_env(tmp_path / "home")
    done = subprocess.run([sys.executable, "-m", "av_cli.main", "migrate", str(tmp_path / "sample"), "--into",
                           str(tmp_path / "moved"), "--yes"], cwd=tmp_path, env=env, capture_output=True, text=True,
                          encoding="utf-8", stdin=subprocess.DEVNULL)
    assert "run av checkout main" in done.stdout, done.stdout + done.stderr


def test_missing_lfs_content_is_not_called_done(tmp_path):
    make_sample().build(tmp_path / "sample", unfetched=True)
    env = subprocess_env(tmp_path / "home")
    code, moved = av(tmp_path, env, "migrate", str(tmp_path / "sample"), "--into", str(tmp_path / "moved"), "--yes")
    assert code == 30 and "model.bin" in json.dumps(moved)
