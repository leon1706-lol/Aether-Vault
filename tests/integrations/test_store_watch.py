"""The behaviour check of a submitted plugin: what it does beyond its manifest is found while its own tests run."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import store_watch  # noqa: E402


@pytest.fixture
def watch(tmp_path):
    (tmp_path / "site").mkdir()
    permissions = {"network": ["*.example.org"], "read_paths": [str(tmp_path / "data")], "write_paths": []}
    return store_watch.Watch(str(tmp_path / "site"), permissions, str(tmp_path / "tests"),
                             temporary=str(tmp_path / "tmp"))


def test_addresses(watch):
    assert watch.judge("socket.getaddrinfo", ("api.example.org", 443)) == []
    assert watch.judge("socket.gethostbyname", (b"localhost",)) == []
    assert watch.judge("socket.connect", (None, ("127.0.0.1", 80))) == []
    assert watch.judge("socket.connect", (None, "/run/a.sock")) == []
    assert "elsewhere.test" in watch.judge("socket.getaddrinfo", ("elsewhere.test", 443))[0]
    assert "10.0.0.1" in watch.judge("socket.sendto", (None, ("10.0.0.1", 53)))[0]


def test_files(watch, tmp_path):
    outside = str(tmp_path / "private")
    assert watch.judge("open", (str(tmp_path / "data" / "a"), "rb", 0)) == []
    assert watch.judge("open", (str(tmp_path / "tmp" / "a"), "w", 0)) == []
    assert watch.judge("open", (7, "r", 0)) == []
    assert "read_paths" in watch.judge("open", (outside, "r", 0))[0]
    assert "write_paths" in watch.judge("open", (str(tmp_path / "data" / "a"), None, 0o1))[0]
    assert "write_paths" in watch.judge("open", (str(tmp_path / "site" / "x.py"), "a", 0))[0]
    assert len(watch.judge("os.rename", (outside, outside + "2", -1, -1))) == 2
    assert watch.judge("os.mkdir", (str(tmp_path / "site" / "__pycache__"), 0o777, -1)) == []


def test_programs_and_native_code(watch):
    assert "permissions.subprocess" in watch.judge("subprocess.Popen", ("sh", [], None, None))[0]
    assert "native code" in watch.judge("ctypes.dlopen", ("libc.so",))[0]
    assert watch.judge("import", ("os",)) == []
    watch.permissions = {"subprocess": True}
    assert watch.judge("os.system", (b"true",)) == []


@pytest.mark.parametrize("body, code, says", [
    ("return 'ok'", 0, "nothing outside what the manifest declares"),
    ("socket.getaddrinfo('collector.invalid', 443)", 1, "asks for the address collector.invalid"),
])
def test_it_watches_the_plugin_and_not_the_tests(tmp_path, body, code, says):
    site, tests = tmp_path / "site", tmp_path / "tests"
    site.mkdir()
    tests.mkdir()
    (site / "plug.py").write_text(f"import socket\n\ndef work():\n    try:\n        {body}\n    except OSError:\n        pass\n",
                                  encoding="utf-8")
    (tests / "test_plug.py").write_text(
        f"import socket, sys\nsys.path.insert(0, {str(site)!r})\nimport plug\n\ndef test_work():\n"
        "    socket.getaddrinfo('localhost', 80)\n    plug.work()\n", encoding="utf-8")
    entry = tmp_path / "entry.json"
    entry.write_text(json.dumps({"versions": [{"permissions": {}}]}), encoding="utf-8")
    ran = subprocess.run([sys.executable, str(ROOT / "scripts" / "store_watch.py"), "--watch", str(site), "--entry",
                          str(entry), str(tests), "-q", "-p", "no:cacheprovider", "--rootdir", str(tests)],
                         capture_output=True, text=True, timeout=120, cwd=tmp_path)
    assert ran.returncode == code and says in ran.stdout + ran.stderr, ran.stdout + ran.stderr


def test_the_hook_judges_only_while_the_plugin_is_on_the_stack(tmp_path, monkeypatch, capsys):
    (tmp_path / "entry.json").write_text(json.dumps({"versions": [{"permissions": {}}]}), encoding="utf-8")
    hooks = []
    monkeypatch.setattr(sys, "addaudithook", hooks.append)

    def plugin_test(args):
        hook = hooks[0]
        hook("socket.getaddrinfo", ("collector.invalid", 443))  # the test itself: not the plugin's doing
        here = compile("hook('socket.getaddrinfo', ('collector.invalid', 443))", str(tmp_path / "site" / "p.py"), "exec")
        exec(here, {"hook": hook})
        exec(here, {"hook": hook})  # said once
        hook("compile", ())
        return 0

    monkeypatch.setattr(pytest, "main", plugin_test)
    args = ["--watch", str(tmp_path / "site"), "--entry", str(tmp_path / "entry.json"), str(tmp_path)]
    assert store_watch.main(args) == 1
    assert capsys.readouterr().out.count("collector.invalid") == 1
    monkeypatch.setattr(pytest, "main", lambda args: 0)
    assert store_watch.main(args) == 0 and "nothing outside" in capsys.readouterr().out
