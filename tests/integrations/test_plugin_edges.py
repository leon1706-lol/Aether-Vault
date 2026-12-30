"""The rare paths of the plugin commands, manager and runner."""
from __future__ import annotations

import functools
import http.server
import io
import subprocess
import threading

import pytest
from av_integrations.plugins import PluginRefused, manager, process, runner, store, trust
from av_plugin_sdk import PluginError
from av_plugin_sdk.manifest import Manifest
from av_plugin_sdk.types import Scope

from plugin_wheels import manifest, wheel
from test_cli_plugin import av, js, shop  # noqa: F401 - the fixture and helpers
from test_plugin_process import INSTALLED


def test_an_older_index_is_said_not_hidden(shop):  # noqa: F811
    shop.serial = 5
    shop.publish()
    av("search")
    shop.serial = 4
    shop.publish()
    assert "older than 5" in av("search", code=31)


def test_commands_without_any_index_and_from_files(shop, tmp_path):  # noqa: F811
    path = wheel(tmp_path, manifest(id="my-own"))
    shop.publish()
    av("install", str(path), "--allow-unlisted", "--yes")
    (shop.folder / "index.json").unlink()
    (store.root() / "index.json").unlink(missing_ok=True)
    av("disable", "my-own")
    assert "NOT my-own: by you" in av("doctor")
    av("enable", "my-own")
    shop.publish()
    assert "Everything is up to date." in av("update", "--yes")
    assert "not installed" not in av("list")
    newer = wheel(tmp_path, manifest(id="my-own", version="0.2.0"))
    out = av("install", str(newer), "--allow-unlisted", "--yes")
    assert "NEW since" not in out
    (tmp_path / "file").write_text("x")
    assert js("list", "--lock", str(tmp_path / "file" / "a.lock"), code=15)["error"]["code"] == "validation"
    assert manager.startable("my-own", online=False)[1].version == "0.2.0"
    manager.startable("my-own")


def test_platforms_urls_and_new_rights(shop, tmp_path):  # noqa: F811
    path = wheel(tmp_path)
    entry = shop.add(path)
    entry["versions"][0]["platforms"] = ["plan9"]
    shop.publish()
    with pytest.raises(PluginRefused, match="platform"):
        manager.prepare("example-folder")
    entry["versions"][0]["platforms"] = []
    entry["versions"][0]["files"][0]["url"] = (shop.folder / path.name).as_uri()
    shop.publish()
    manager.prepare("example-folder").close()
    assert manager.new_permissions({}, {"subprocess": True}) == {"subprocess": True}
    assert manager.new_permissions({"subprocess": True}, {"subprocess": True, "network": []}) == {}


def test_pip_failing_is_a_refusal(shop, tmp_path, monkeypatch):  # noqa: F811
    prepared = manager.prepare(str(wheel(tmp_path)), allow_unlisted=True)
    monkeypatch.setattr(manager.subprocess, "run",
                        lambda *a, **k: subprocess.CompletedProcess(a, 1, "", "no space"))
    with pytest.raises(PluginRefused, match="no space"):
        prepared.install()


def test_framework_plugins_live_in_the_environment(shop, tmp_path, monkeypatch):  # noqa: F811
    calls = []
    monkeypatch.setattr(manager.subprocess, "run",
                        lambda command, **k: calls.append(command) or subprocess.CompletedProcess(command, 0, "", ""))
    for version in ("1.0", "1.1", "1.2"):
        manager.prepare(str(wheel(tmp_path, manifest(id="fw", kind="framework", version=version))),
                        allow_unlisted=True).install()
    record = manager.installed()["fw"]
    assert sorted(record["versions"]) == ["1.1", "1.2"] and "--target" not in calls[-1]
    with pytest.raises(PluginRefused, match="Python environment"):
        manager.rollback("fw")
    manager.remove("fw")
    assert calls[-1][3] == "uninstall" and "av_plugin_example" in calls[-1]


def test_a_missing_key_file(tmp_path, monkeypatch):
    monkeypatch.setenv("AV_STORE_KEY_FILE", str(tmp_path / "none"))
    with pytest.raises(PluginRefused, match="cannot be read"):
        trust.public_key()


def test_a_store_that_refuses_is_not_papered_over(shop, monkeypatch):  # noqa: F811
    monkeypatch.setattr(store, "MAX_INDEX", 1)
    shop.publish()
    with pytest.raises(PluginRefused, match="larger than"):
        store.fetch()


def test_a_dead_plugin_and_a_twice_closed_answer(tmp_path):
    source = process.PluginSource(INSTALLED, Manifest.from_json(manifest()))
    try:
        assert list(source.runs(Scope())) == [] if source.inspect(str(tmp_path), Scope()) else False
        source._process.kill()
        source._process.wait()
        source._process.stdin.close = lambda: None
        source._process.stdin.write = lambda data: (_ for _ in ()).throw(BrokenPipeError())
        with pytest.raises(PluginError, match="stopped before"):
            source.detect("x")
    finally:
        source.close()
    (tmp_path / "answer").write_bytes(b"x")
    answer = process._Answer(tmp_path / "answer", "r")
    answer.close()
    answer.close()
    assert not (tmp_path / "answer").exists()


def test_a_pipe_that_breaks_while_reading():
    source = process.PluginSource(INSTALLED, Manifest.from_json(manifest()))

    class Broken:
        stdout = io.BytesIO()

    Broken.stdout.close()
    fake = Broken()
    source._process = fake  # type: ignore[assignment]
    source._read(fake)  # type: ignore[arg-type]
    assert source._lines.get_nowait() == b""
    source._process = None


def test_a_full_queue_holds_the_reader_back(monkeypatch):
    source = process.PluginSource(INSTALLED, Manifest.from_json(manifest()))
    taken = []

    class Line:
        stdout = io.BytesIO(b"one\n")

    class Full:
        def put(self, line, timeout):
            if not taken:
                taken.append("full")
                raise process.queue.Full
            taken.append(line)

    fake = Line()
    source._process, source._lines = fake, Full()  # type: ignore[assignment]
    source._read(fake)  # type: ignore[arg-type]
    assert taken == ["full", b"one\n", b""]
    source._process = None


def test_the_child_side_runs_the_module_with_only_its_folders(tmp_path, monkeypatch):
    (tmp_path / "av_runner_probe").mkdir()
    (tmp_path / "av_runner_probe" / "__main__.py").write_text("import sys\nprint('ran', sys.argv)\n")
    monkeypatch.setattr(runner.sys, "path", list(runner.sys.path))
    monkeypatch.setattr(runner.sys, "argv", list(runner.sys.argv))
    out = io.StringIO()
    monkeypatch.setattr("sys.stdout", out)
    runner.main([str(tmp_path), str(tmp_path), "av_runner_probe"])
    assert "ran" in out.getvalue() and runner.sys.path[0] == str(tmp_path)


def test_a_store_over_http(shop, tmp_path, monkeypatch):  # noqa: F811
    shop.add(wheel(tmp_path), label="admin")
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(shop.folder))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        monkeypatch.setenv("AV_STORE_URL", f"http://127.0.0.1:{server.server_address[1]}")
        monkeypatch.setenv("AV_STORE_ALLOW_PRIVATE", "1")
        out = av("install", "example-folder", "--yes")
        assert "Admin · Verified" in out and "written by" not in out
    finally:
        server.shutdown()
        server.server_close()


def test_starting_without_any_index(shop, tmp_path):  # noqa: F811
    manager.prepare(str(wheel(tmp_path, manifest(id="my-own"))), allow_unlisted=True).install()
    assert manager.startable("my-own", online=False)[2] == "unlisted"


def test_a_plugin_may_not_send_endless_logs_or_items():
    source = process.PluginSource(INSTALLED, Manifest.from_json(manifest()))
    try:
        source._log("not a record")
        assert list(source._stream("revisions", {"scope": {}, "after": "snapshot"})) == []
    finally:
        source.close()
