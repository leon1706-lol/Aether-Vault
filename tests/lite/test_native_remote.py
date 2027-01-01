"""`av clone`, `pull` and `fetch` in the native launcher against the Python path: same files, same answers."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

from .registry import make_registry, registry  # noqa: F401 - fixtures

ROOT = Path(__file__).resolve().parents[2]
EXE = Path(sys.executable).parent / ("av.exe" if os.name == "nt" else "av")
DROPPED = ("AV_NO_NATIVE_NET", "AV_COMPRESS", "AV_ACCESS_TOKEN", "AV_REMOTE_URL", "AV_API_TOKEN", "HTTP_PROXY",
           "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy")


def _launcher() -> bool:
    try:
        done = subprocess.run([str(EXE), "--av-launcher-info"], capture_output=True, timeout=30)
    except OSError:
        return False
    return done.returncode == 0


pytestmark = pytest.mark.skipif(not EXE.is_file() or not _launcher(), reason="the native launcher is not built")


@pytest.fixture
def env(tmp_path):
    env = {k: v for k, v in os.environ.items() if k not in DROPPED}
    env.update(HOME=str(tmp_path / "home"), USERPROFILE=str(tmp_path / "home"), AV_CLIENT_EDITION="lite",
               AV_NO_DAEMON="1", AV_LAUNCHER_TRACE="1", PYTHONPATH=str(ROOT / "python"), PYTHONUTF8="1")
    (tmp_path / "home").mkdir()
    return env


def run(env, cwd, *args, native=True, code=0):
    """`av ARGS`; returns (stdout, the launcher's debug trace)."""
    extra = {} if native else {"AV_NO_NATIVE_NET": "1"}
    done = subprocess.run([str(EXE), *args], cwd=cwd, env={**env, **extra}, capture_output=True, timeout=180)
    out, err = done.stdout.decode("utf-8"), done.stderr.decode("utf-8", "replace")
    assert code is None or done.returncode == code, f"{args} -> {done.returncode}\n{out}\n{err}"
    return out, err


def took_native(trace: str, command: str) -> bool:
    return f"native {command}\n" in trace.replace("\r", "")


def make_source(env, tmp_path, url, *, big=False):
    source = tmp_path / "source"
    source.mkdir()
    name = f"native-{uuid.uuid4().hex[:10]}"
    run(env, source, "init", native=False)
    config = json.loads((source / ".av" / "config").read_text())
    config["project_name"] = name
    (source / ".av" / "config").write_text(json.dumps(config, indent=2))
    run(env, source, "remote", "add", "origin", url, native=False)
    (source / "sub dir").mkdir()
    (source / "sub dir" / "notes-ü.txt").write_bytes(f"first {name}\r\nsecond ü\n".encode())
    (source / "model.bin").write_bytes(os.urandom(3 * 1024 * 1024 if big else 4096))
    for i in range(20):
        (source / f"small-{i:02}.dat").write_bytes(f"{name} {i}\n".encode() * 3)
    run(env, source, "add", ".", native=False)
    run(env, source, "commit", "-m", "first ü", "--metric", "loss=0.25", "--metric", "acc=1e-07", native=False)
    run(env, source, "push", native=False)
    return source, name


def snapshot(root: Path) -> dict:
    """Every file of a clone, with the values that legitimately differ between two runs taken out."""
    found = {}
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root).as_posix()
        if path.is_dir() or rel in (".av/lock", ".av/queue.lock", ".av/journal", ".av/actions.jsonl"):
            continue
        data = path.read_bytes()
        if rel == ".av/index":
            index = json.loads(data)
            for entry in index["entries"].values():
                assert entry.pop("mtime_ns") > 0
            data = json.dumps(index, sort_keys=False).encode()
        elif rel.startswith(".av/logs/"):
            lines = [json.loads(line) for line in data.decode().splitlines()]
            for line in lines:
                assert line.pop("time").endswith("+00:00")
            data = json.dumps(lines).encode()
        found[rel] = data
    return found


@pytest.fixture(params=["text", "json"])
def output(request):
    return [] if request.param == "text" else ["--output", "json"]


def same_answer(native_out: str, python_out: str, output, swap=("", "")):
    python_out = python_out.replace(swap[0], swap[1]) if swap[0] else python_out
    if output:
        a, b = json.loads(native_out), json.loads(python_out)
        a["meta"].pop("version"), b["meta"].pop("version")
        assert a == b
        assert list(a["data"]) == list(b["data"])
    else:
        assert native_out == python_out


def test_clone_is_the_same_both_ways(env, registry, tmp_path, output):
    _, name = make_source(env, tmp_path, registry.url, big=True)
    n_out, trace = run(env, tmp_path, *output, "clone", name, "by-native", "--remote-url", registry.url)
    assert took_native(trace, "clone"), trace
    p_out, _ = run(env, tmp_path, *output, "clone", name, "by-python", "--remote-url", registry.url, native=False)
    swap = (json.dumps(str(tmp_path / "by-python"))[1:-1], json.dumps(str(tmp_path / "by-native"))[1:-1]) if output \
        else (str(tmp_path / "by-python"), str(tmp_path / "by-native"))
    same_answer(n_out, p_out, output, swap)
    native, python = snapshot(tmp_path / "by-native"), snapshot(tmp_path / "by-python")
    assert sorted(native) == sorted(python)
    for rel in native:
        assert native[rel] == python[rel], (rel, native[rel], python[rel])
    assert not list(tmp_path.glob("*.av-clone-*"))
    out, _ = run(env, tmp_path / "by-native", "status", native=False)
    assert "modified" not in out.lower()


def test_pull_is_the_same_both_ways(env, registry, tmp_path, output):
    source, name = make_source(env, tmp_path, registry.url)
    for copy in ("by-native", "by-python"):
        run(env, tmp_path, "clone", name, copy, "--remote-url", registry.url, native=False)
    n_out, trace = run(env, tmp_path / "by-native", *output, "pull")
    assert took_native(trace, "pull"), trace
    p_out, _ = run(env, tmp_path / "by-python", *output, "pull", native=False)
    same_answer(n_out, p_out, output)  # already up to date
    for i in (1, 2):
        (source / "sub dir" / "notes-ü.txt").write_bytes(f"round {i} {name}\n".encode())
        (source / f"added-{i}.dat").write_bytes(f"{name} added {i}\n".encode())
        run(env, source, "add", ".", native=False)
        run(env, source, "commit", "-m", f"round {i}", native=False)
    run(env, source, "push", native=False)
    n_out, trace = run(env, tmp_path / "by-native", *output, "pull")
    assert took_native(trace, "pull"), trace
    p_out, _ = run(env, tmp_path / "by-python", *output, "pull", native=False)
    same_answer(n_out, p_out, output)
    native, python = snapshot(tmp_path / "by-native"), snapshot(tmp_path / "by-python")
    assert sorted(native) == sorted(python)
    for rel in native:
        assert native[rel] == python[rel], rel


def test_pull_hands_anything_unusual_to_python(env, registry, tmp_path):
    source, name = make_source(env, tmp_path, registry.url)
    run(env, tmp_path, "clone", name, "copy", "--remote-url", registry.url, native=False)
    (source / "model.bin").write_bytes(f"changed {name}".encode())
    run(env, source, "add", ".", native=False)
    run(env, source, "commit", "-m", "next", native=False)
    run(env, source, "push", native=False)
    (tmp_path / "copy" / "model.bin").write_bytes(b"my own edit")
    shutil.copytree(tmp_path / "copy", tmp_path / "twin")  # Python's pull stores commits even when it refuses
    _, trace = run(env, tmp_path / "copy", "pull", code=_dirty_code(env, tmp_path / "twin"))
    assert "handed to Python: the working tree has changes" in trace
    assert (tmp_path / "copy" / "model.bin").read_bytes() == b"my own edit"


def test_pull_hands_a_file_where_a_folder_belongs_to_python(env, registry, tmp_path):
    source, name = make_source(env, tmp_path, registry.url)
    run(env, tmp_path, "clone", name, "copy", "--remote-url", registry.url, native=False)
    (source / "late").mkdir()
    (source / "late" / "inner.txt").write_bytes(f"in a folder {name}".encode())
    run(env, source, "add", ".", native=False)
    run(env, source, "commit", "-m", "folder", native=False)
    run(env, source, "push", native=False)
    (tmp_path / "copy" / "late").write_bytes(b"my own file")
    _, trace = run(env, tmp_path / "copy", "pull", code=15)
    assert "handed to Python: a file is where a folder belongs" in trace
    assert (tmp_path / "copy" / "late").read_bytes() == b"my own file"


def _dirty_code(env, repo) -> int:
    """The exit code Python's pull gives this repository (the native path must end with the same)."""
    return subprocess.run([str(EXE), "pull"], cwd=repo, env={**env, "AV_NO_NATIVE_NET": "1"},
                          capture_output=True, timeout=120).returncode


def test_fetch_is_the_same_both_ways(env, registry, tmp_path, output):
    _, name = make_source(env, tmp_path, registry.url, big=True)
    run(env, tmp_path, "clone", name, "copy", "--remote-url", registry.url, native=False)
    copy = tmp_path / "copy"
    objects = copy / ".av" / "objects"

    def fetch(native):
        shutil.rmtree(objects)
        objects.mkdir()
        out, trace = run(env, copy / "sub dir", *output, "fetch", "--all", native=native)
        assert took_native(trace, "fetch") == native, trace
        return out, {p.relative_to(objects).as_posix(): p.read_bytes() for p in objects.rglob("*") if p.is_file()}

    n_out, n_objects = fetch(True)
    p_out, p_objects = fetch(False)
    same_answer(n_out, p_out, output)
    assert n_objects == p_objects
    for args in (["fetch", "--all"], ["fetch", "notes-ü.txt"]):
        n_out, trace = run(env, copy / "sub dir", *output, *args)
        assert took_native(trace, "fetch"), trace
        p_out, _ = run(env, copy / "sub dir", *output, *args, native=False)
        same_answer(n_out, p_out, output)


@pytest.mark.parametrize("setting", [{"AV_NO_NATIVE_NET": "1"}, {"AV_COMPRESS": "zstd"},
                                     {"HTTP_PROXY": "http://127.0.0.1:9"}, {"AV_ACCESS_TOKEN": "x"}])
def test_environment_settings_hand_over(env, registry, tmp_path, setting):
    _, name = make_source(env, tmp_path, registry.url)
    env = {**env, **setting, "NO_PROXY": "127.0.0.1"}
    _, trace = run(env, tmp_path, "clone", name, "copy", "--remote-url", registry.url)
    assert f"handed to Python: {next(iter(setting))} is set" in trace


def test_a_tampered_object_is_refused_by_both_paths(env, make_registry, tmp_path):
    registry = make_registry()
    _, name = make_source(env, tmp_path, registry.url)
    victim = max((p for p in (registry.data_dir / "objects").rglob("*") if p.is_file()), key=lambda p: p.stat().st_size)
    victim.write_bytes(b"tampered")
    done = subprocess.run([str(EXE), "clone", name, "copy", "--remote-url", registry.url], cwd=tmp_path, env=env,
                          capture_output=True, timeout=120)
    assert done.returncode != 0
    assert b"handed to Python" in done.stderr
    assert not (tmp_path / "copy" / "model.bin").exists() and not list(tmp_path.glob("*.av-clone-*"))


def test_the_sdk_fetch_uses_the_same_downloader(env, registry, tmp_path, monkeypatch):
    from python.av_cli import core
    from python.av_engine.client import VaultClient
    from python.av_sdk import Repo

    if not hasattr(core._get_aether_core(), "download_objects"):
        pytest.skip("aether_core is not built with the downloader")
    for name in DROPPED:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    _, name = make_source(env, tmp_path, registry.url, big=True)
    run(env, tmp_path, "clone", name, "copy", "--remote-url", registry.url, native=False)
    objects = tmp_path / "copy" / ".av" / "objects"
    wanted = sorted(p.relative_to(objects).as_posix() for p in objects.rglob("*") if p.is_file())
    shutil.rmtree(objects)
    objects.mkdir()

    def refuse(*args, **kwargs):
        raise AssertionError("the Python downloader ran")

    with monkeypatch.context() as patched:
        patched.setattr(VaultClient, "download_object", refuse)
        patched.setattr(VaultClient, "download_objects_batch", refuse)
        with Repo(tmp_path / "copy") as repo:
            first = repo.fetch(fetch_all=True)
    assert sorted(p.relative_to(objects).as_posix() for p in objects.rglob("*") if p.is_file()) == wanted
    shutil.rmtree(objects)
    objects.mkdir()
    monkeypatch.setenv("AV_NO_NATIVE_NET", "1")
    with Repo(tmp_path / "copy") as repo:
        second = repo.fetch(fetch_all=True)
    key = lambda item: (item["path"], item["hash"])  # noqa: E731 - batch and single downloads report in other orders
    assert sorted(first["fetched"], key=key) == sorted(second["fetched"], key=key)
    assert (first["bytes"], first["already_local"]) == (second["bytes"], second["already_local"])


def commit_locally(env, source, name, i):
    (source / f"pushed-{i}.dat").write_bytes(f"{name} pushed {i}\n".encode())
    run(env, source, "add", ".", native=False)
    run(env, source, "commit", "--no-upload", "-m", f"push {i}")


def test_push_is_the_same_both_ways(env, registry, tmp_path, output):
    answers = {}
    for native in (True, False):
        work = tmp_path / str(native)
        work.mkdir()
        source, name = make_source(env, work, registry.url)
        run(env, source, *output, "push", native=native)  # nothing pending
        commit_locally(env, source, name, 1)  # the native commit leaves a journal behind
        commit_locally(env, source, name, 2)
        out, trace = run(env, source, *output, "push", native=native)
        assert took_native(trace, "push") is native, trace
        answers[native] = out
        assert not (source / ".av" / "pending_push").exists()
        run(env, tmp_path, "clone", name, f"copy-{native}", "--remote-url", registry.url, native=False)
        assert (tmp_path / f"copy-{native}" / "pushed-2.dat").read_text() == f"{name} pushed 2\n"
    same_answer(answers[True], answers[False], output)
    assert (tmp_path / "True" / "source" / ".av" / "journal").stat().st_size == 0
    actions = (tmp_path / "True" / "source" / ".av" / "actions.jsonl").read_text().splitlines()
    assert json.loads(actions[-1])["action"] == "commit"


def test_push_hands_over_what_it_does_not_handle(env, registry, tmp_path):
    source, name = make_source(env, tmp_path, registry.url)
    commit_locally(env, source, name, 1)
    queue = source / ".av" / "pending_push"
    queued = json.loads(queue.read_text())

    def handed_over(reason, *args):
        _, trace = run(env, source, "push", *args, code=None)
        assert f"handed to Python: {reason}" in trace, trace
        queue.write_text(json.dumps(queued))

    handed_over("an option", "--tags")
    (source / ".av" / "pending_tags").write_text("[]")
    handed_over("pending_tags exists")
    (source / ".av" / "pending_tags").unlink()
    queue.write_text(json.dumps([{**queued[0], "remote": "other"}]))
    handed_over("a commit queued for another remote")
    queue.write_text(json.dumps([{"commit_hash": "0" * 64, "ref_name": None}]))
    handed_over("a queued commit file is missing")
    queue.write_text(json.dumps([{**queued[0], "ref_name": "a b"}]))
    handed_over("an unusual ref name")
    _, trace = run(env, source, "push", code=None)  # a lost ref race is Python's to explain
    assert "handed to Python" not in trace or "answered" in trace
