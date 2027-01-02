"""`av bridge` for DVC with the real `dvc`: push to the local server, pull it back into another cache."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
import requests
from click.testing import CliRunner

from av_areas.integrations.command import bridge as cmd_bridge
from av_areas.integrations.service import bridges
from av_cli import core
from av_cli.main import cli
from av_core.errors import AVError
from av_integrations.bridges import dvc_server
from av_integrations.bridges.dvc_server import TOKEN_HEADER, DvcServer
from av_integrations.bridges.store import BridgeError, Store

SCRIPTS = Path(sys.executable).parent
pytestmark = pytest.mark.skipif(not shutil.which("dvc", path=f"{SCRIPTS}{os.pathsep}{os.environ['PATH']}"), reason="needs dvc")


@pytest.fixture(autouse=True)
def _environment(monkeypatch):
    monkeypatch.setenv("PATH", f"{SCRIPTS}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("DVC_NO_ANALYTICS", "true")
    monkeypatch.delenv("HTTP_PROXY", raising=False)
    monkeypatch.delenv("HTTPS_PROXY", raising=False)


def dvc(folder, *args):
    done = subprocess.run(["dvc", *args], cwd=folder, capture_output=True, encoding="utf-8", errors="replace", timeout=180)
    assert done.returncode == 0, done.stderr + done.stdout
    return done.stdout


def run(folder, monkeypatch, *args, **kwargs):
    monkeypatch.chdir(folder)
    return CliRunner().invoke(cli, list(args), **kwargs)


@pytest.fixture
def project(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    dvc(work, "init", "--no-scm")
    return work


def serving(repo, saved):
    server = DvcServer(repo, saved["port"], saved["token"])
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    return server, thread


def stop(server, thread):
    server.shutdown()
    thread.join()
    server.close_session()
    server.server_close()


def test_push_and_pull_through_av(project, tmp_path, monkeypatch):
    store = tmp_path / "vault"
    done = run(project, monkeypatch, "--output", "json", "bridge", "setup", "dvc", "--repo", str(store), "--yes")
    assert done.exit_code == 0, done.output
    assert json.loads(run(project, monkeypatch, "--output", "json", "bridge", "status").output)["data"]["dvc"]["active"]
    saved = json.loads((project / ".dvc" / "tmp" / "av-bridge.json").read_text(encoding="utf-8"))
    (project / "model.bin").write_bytes(os.urandom(3_000_000))
    (project / "data").mkdir()
    for n in range(5):
        (project / "data" / f"{n}.txt").write_text(f"row {n}", encoding="utf-8")
    dvc(project, "add", "model.bin", "data")
    original = (project / "model.bin").read_bytes()

    server, thread = serving(store, saved)
    try:
        dvc(project, "push")
        for path in (project / ".dvc" / "cache").rglob("*"):
            if path.is_file():
                path.chmod(0o666)
        shutil.rmtree(project / ".dvc" / "cache")
        (project / "model.bin").chmod(0o666)
        (project / "model.bin").unlink()
        dvc(project, "pull")
        assert (project / "model.bin").read_bytes() == original
    finally:
        stop(server, thread)
    assert not list(server.temporary.iterdir())
    held = Store(store, "dvc")
    assert held._tip(held.pending) is None and len(held.entries()) == 7  # model, five rows, the folder list
    assert f"files/md5/{hashlib.md5(original).hexdigest()[:2]}/{hashlib.md5(original).hexdigest()[2:]}" in held.entries()


def test_the_server_refuses_what_is_not_dvc(tmp_path, monkeypatch):
    vault = tmp_path / "v"
    vault.mkdir()
    core._init_repo_structure(vault)
    server, thread = serving(vault, {"port": 0, "token": "right"})
    base = f"http://127.0.0.1:{server.server_address[1]}"
    ok = {TOKEN_HEADER: "right"}
    data = b"payload"
    md5 = hashlib.md5(data).hexdigest()
    url = f"{base}/files/md5/{md5[:2]}/{md5[2:]}"
    try:
        assert requests.put(url, data=data).status_code == 401
        assert requests.put(url, data=data, headers={TOKEN_HEADER: "wrong"}).status_code == 401
        assert requests.head(url).status_code == 401 and requests.get(url).status_code == 401
        for path in ("/", "/files/md5/../../x", "/files/sha256/ab/" + "0" * 30, "/files/md5/ab/short"):
            assert requests.get(base + path, headers=ok).status_code == 404
        assert requests.head(url, headers=ok).status_code == 404 and requests.get(url, headers=ok).status_code == 404
        assert requests.put(url, data=b"other", headers=ok).status_code == 422
        assert requests.put(url, data=iter([data[:3], data[3:]]), headers=ok).status_code == 201  # chunked
        assert requests.head(url, headers=ok).headers["Content-Length"] == str(len(data))
        assert requests.get(url, headers=ok).content == data

        import socket

        for request in (b"PUT %s HTTP/1.1\r\nX-AV-Token: right\r\nTransfer-Encoding: chunked\r\n\r\nzz\r\n",
                        b"PUT %s HTTP/1.1\r\nX-AV-Token: right\r\nTransfer-Encoding: chunked\r\n\r\n3\r\nabcXX",
                        b"PUT %s HTTP/1.1\r\nX-AV-Token: right\r\n\r\n",
                        b"PUT %s HTTP/1.1\r\nX-AV-Token: right\r\nContent-Length: 9\r\n\r\nab"):
            with socket.create_connection(("127.0.0.1", server.server_address[1]), timeout=30) as raw:
                raw.sendall(request % url[len(base):].replace(md5[2:], "0" * 30).encode())
                raw.shutdown(socket.SHUT_WR)
                assert raw.recv(100).startswith(b"HTTP/1.1 400")
        monkeypatch.setattr(dvc_server, "MAX_FILE", 3)
        assert requests.put(base + "/files/md5/ab/" + "1" * 30, data=data, headers=ok).status_code == 400

        stored = next(p for p in (vault / ".av" / "objects").rglob("*") if p.is_file() and p.read_bytes() == data)
        stored.write_bytes(b"spoiled")
        assert requests.get(url, headers=ok).status_code == 500

        monkeypatch.setattr(dvc_server, "FOLD_AFTER", 0.0)
        for _ in range(100):
            if not server.last_upload:
                break
            time.sleep(0.05)
        assert server.store._tip(server.store.pending) is None and server.store._tip(server.store.branch)
    finally:
        stop(server, thread)


def test_the_token_is_never_read_as_an_option(project, monkeypatch):
    ready = run(project, monkeypatch, "bridge", "setup", "dvc", "--yes")
    assert ready.exit_code == 0, ready.output
    local = (project / ".dvc" / "config.local").read_text(encoding="utf-8")
    token = local.split("password =")[-1].split()[0] if "password =" in local else local.split("=")[-1].strip()
    assert all(c in "0123456789abcdef" for c in token) and len(token) == 64, local


def test_setup_asks_and_remove_restores(project, tmp_path, monkeypatch):
    dvc(project, "remote", "add", "--local", "old", str(tmp_path / "old"))
    dvc(project, "config", "--local", "core.remote", "old")
    done = run(project, monkeypatch, "--output", "json", "bridge", "setup", "dvc")
    assert done.exit_code != 0 and "default remote" in done.output
    assert "setup dvc" in run(project, monkeypatch, "bridge", "serve").output
    monkeypatch.setattr(cmd_bridge, "_at_terminal", lambda: True)
    assert run(project, monkeypatch, "bridge", "setup", "dvc", input="y\n").exit_code == 0
    assert dvc(project, "config", "--local", "core.remote").strip() == "av"
    assert run(project, monkeypatch, "bridge", "setup", "dvc", "--yes").exit_code == 0  # keeps port and the old default
    assert "dvc: stores in" in run(project, monkeypatch, "bridge", "status").output
    assert run(project, monkeypatch, "bridge", "remove", "dvc").exit_code == 0
    assert dvc(project, "config", "--local", "core.remote").strip() == "old"
    assert run(project, monkeypatch, "bridge", "remove", "dvc").exit_code == 0
    assert "dvc: not bridged" in run(project, monkeypatch, "bridge", "status").output


def test_only_a_lost_client_is_silent(tmp_path, capsys):
    vault = tmp_path / "v"
    vault.mkdir()
    core._init_repo_structure(vault)
    server = DvcServer(vault, 0, "t")
    try:
        for error, told in ((ConnectionAbortedError(), False), (RuntimeError("broken"), True)):
            try:
                raise error
            except type(error):
                server.handle_error(None, ("127.0.0.1", 1))
            assert ("broken" in capsys.readouterr().err) is told
    finally:
        server.server_close()


def test_serve_until_stopped_and_a_taken_port(project, monkeypatch):
    ready = run(project, monkeypatch, "bridge", "setup", "dvc", "--yes")
    assert ready.exit_code == 0, ready.output
    monkeypatch.setattr(DvcServer, "serve_forever", lambda self: (_ for _ in ()).throw(KeyboardInterrupt))
    done = run(project, monkeypatch, "bridge", "serve")
    assert done.exit_code == 0 and "Serving DVC" in done.output
    done = run(project, monkeypatch, "--output", "json", "bridge", "serve")
    assert json.loads(done.output)["data"]["serving"].startswith("http://127.0.0.1:")

    saved = json.loads((project / ".dvc" / "tmp" / "av-bridge.json").read_text(encoding="utf-8"))
    holder = DvcServer(Path(saved["repo"]), saved["port"], "t")
    try:
        monkeypatch.setattr(DvcServer, "allow_reuse_address", False)
        monkeypatch.setattr(DvcServer, "server_bind", lambda self: (_ for _ in ()).throw(OSError("in use")))
        assert "already running" in run(project, monkeypatch, "bridge", "serve").output
    finally:
        holder.server_close()


def test_without_dvc_or_a_project(tmp_path, project, monkeypatch):
    outside = tmp_path / "plain"
    outside.mkdir()
    assert "inside a DVC project" in run(outside, monkeypatch, "bridge", "setup", "dvc", "--yes").output
    real = shutil.which
    monkeypatch.setattr(bridges.shutil, "which", lambda name: None if name == "dvc" else real(name))
    assert "dvc is not installed" in run(project, monkeypatch, "bridge", "setup", "dvc", "--yes").output
    monkeypatch.setattr(bridges.shutil, "which", real)
    with pytest.raises(AVError, match="dvc no-such-command failed"):
        bridges._dvc(project, "no-such-command")
    with pytest.raises(BridgeError, match="not an AV repository"):
        Store(tmp_path / "nowhere", "dvc")
