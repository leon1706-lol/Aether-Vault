"""A plugin from others in its own process: what it can and cannot do to AV."""
from __future__ import annotations

import sys
from functools import partial
from pathlib import Path

import pytest
from av_integrations.plugins import PluginRefused, manager, process
from av_plugin_sdk import Connection, Context, Damaged, PluginError
from av_plugin_sdk.manifest import Manifest
from av_plugin_sdk.types import FileItem, Scope

from plugin_wheels import TEMPLATE, manifest

INSTALLED = TEMPLATE.parent


def plugin(timeout: float = 60.0, context: Context | None = None, **changes) -> process.PluginSource:
    return process.PluginSource(INSTALLED, Manifest.from_json(manifest(**changes)), context, timeout=timeout)


def test_the_template_plugin_reads_a_folder(tmp_path):
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "a.txt").write_bytes(b"hello")
    source = plugin()
    try:
        assert source.detect(str(tmp_path)).platform == "folder"
        assert source.detect(str(tmp_path / "none")) is None
        assert source.inspect(str(tmp_path), Scope()).files == 1
        revision, = source.revisions(Scope())
        for item in source.files(revision.id):  # opening while listing must not block
            with source.open(item) as data:
                assert data.read() == b"hello"
            with source.open(item, 2) as data:
                assert data.read() == b"llo"
        assert list(source.runs(Scope())) == []
        with pytest.raises(PluginError) as error:
            source.inspect(str(tmp_path / "none"), Scope())
        assert error.value.code == "not_found"
        with pytest.raises(Damaged):
            source.open(FileItem(path="../x", size=1))
        private = source._private
        assert list(private.rglob("*")) is not None
    finally:
        source.close()
    assert not private.exists()
    source.close()


FAKE = r'''
import json, os, sys, time
mode, private = sys.argv[1], os.environ.get("TMP", "")
def send(x): sys.stdout.write(x + "\n"); sys.stdout.flush()
def reply(i, **k): send(json.dumps({"id": i, **k}))
for line in sys.stdin:
    request = json.loads(line); i = request["id"]; method = request["method"]
    if method == "hello":
        reply(i, result={"protocol": 9 if mode == "old" else 1}); continue
    if mode == "env":
        reply(i, result={"platform": ",".join(sorted(os.environ)), "location": os.getcwd()})
    elif mode == "hang": time.sleep(60)
    elif mode == "crash": sys.exit(3)
    elif mode == "garbage": send("not json")
    elif mode == "list": send("[1]")
    elif mode == "long": send("x" * (5 * 1024 * 1024))
    elif mode == "other": reply(999, result=None)
    elif mode == "badtype": reply(i, result={"nothing": 1})
    elif mode == "badrev": send(json.dumps({"id": i, "item": {}})); reply(i, done=True)
    elif mode == "runs":
        reply(i, item={"id": "r1"}); reply(i, done=True)
    elif mode == "flood":
        for n in range(20): reply(i, item={"id": str(n)})
        reply(i, done=True)
    elif mode == "logs":
        send(json.dumps({"event": "log", "record": {"message": "key s3cr3t", "step": "x", "nope": 1, "adapter": "z"}}))
        send(json.dumps({"event": "log", "record": 5}))
        reply(i, result=None)
    elif mode == "secret":
        reply(i, error={"code": "auth", "message": "bad key s3cr3t"})
    elif mode == "outside": reply(i, result={"file": sys.argv[2]})
    elif mode == "nofile": reply(i, result={})
    else: reply(i, result=None)
'''


@pytest.fixture
def fake(tmp_path):
    script = tmp_path / "fake.py"
    script.write_text(FAKE, encoding="utf-8")
    made = []

    def make(mode: str, *extra: str, timeout: float = 30.0, context: Context | None = None, **changes):
        source = process.PluginSource(INSTALLED, Manifest.from_json(manifest(**changes)), context, timeout=timeout,
                                      command=[sys.executable, "-I", str(script), mode, *extra])
        made.append(source)
        return source

    yield make
    for source in made:
        source.close()


def test_it_sees_none_of_the_environment(fake, monkeypatch):
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "nope")
    monkeypatch.setenv("AV_TOKEN", "nope")
    source = fake("env")
    found = source.detect("x")
    names = set(found.platform.split(","))
    assert not names & {"AWS_SECRET_ACCESS_KEY", "AV_TOKEN", "APPDATA", "PYTHONPATH"}
    assert Path(found.location).resolve() == source._private.resolve()


@pytest.mark.parametrize("mode, says", [("hang", "did not answer"), ("crash", "stopped during"),
                                        ("garbage", "not a protocol line"), ("list", "not a protocol line"),
                                        ("long", "not a protocol line"), ("other", "not asked"),
                                        ("badtype", "cannot be read"), ("old", "another protocol")])
def test_a_misbehaving_plugin_is_stopped(fake, mode, says):
    source = fake(mode, timeout=2.0 if mode == "hang" else 30.0)
    with pytest.raises(PluginError, match=says):
        source.inspect("x", Scope())
    assert source._process is None


def test_floods_are_bounded(fake, monkeypatch):
    monkeypatch.setattr(process, "MAX_ITEMS", 5)
    with pytest.raises(PluginError, match="more than 5"):
        list(fake("flood").revisions(Scope()))
    with pytest.raises(PluginError, match="cannot be read"):
        list(fake("badrev").revisions(Scope()))


def test_runs_come_through(fake):
    assert [run.id for run in fake("runs").runs(Scope())] == ["r1"]


def test_logs_and_errors_lose_the_secret(fake, monkeypatch):
    records: list[dict] = []
    context = Context(adapter="example-folder", sink=records.append)
    source = fake("logs", context=context, permissions={"connections": ["s3"]})
    source.connect(Connection("c", "s3", secret="s3cr3t"))
    assert records == [{"migration": "", "adapter": "example-folder", "step": "x", "message": "key ***"}]
    monkeypatch.setattr(process, "MAX_LOGS", 1)
    source.detect("x")
    assert len(records) == 1
    failing = fake("secret", context=Context(), permissions={"connections": ["s3"]})
    with pytest.raises(PluginError) as error:
        failing.connect(Connection("c", "s3", secret="s3cr3t"))
    assert error.value.message == "bad key ***" and error.value.code == "auth"


def test_a_connection_it_did_not_ask_for_is_not_sent(fake):
    with pytest.raises(PluginRefused) as error:
        fake("ok").connect(Connection("c", "s3", secret="x"))
    assert error.value.reason == "permission"
    fake("ok").connect(None)


def test_it_can_only_hand_over_files_of_its_own(fake, tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("private")
    item = FileItem(path="a", size=1)
    for source in (fake("outside", str(secret)), fake("nofile")):
        with pytest.raises(PluginError, match="outside its private folder"):
            source.open(item)
    assert secret.read_text() == "private"


def test_what_is_run(tmp_path, monkeypatch):
    m = Manifest.from_json(manifest(permissions={"network": ["example.org"]}))
    command = process.command_for(INSTALLED, m, tmp_path)
    assert command[1:4] == ["-I", "-X", "utf8"] and command[-1] == "av_plugin_example"
    docker = process.command_for(INSTALLED, m, tmp_path, isolate="docker")
    assert docker[:6] == ["docker", "run", "-i", "--rm", "--network", "bridge"]
    assert process.command_for(INSTALLED, Manifest.from_json(manifest()), tmp_path, isolate="docker")[5] == "none"
    with pytest.raises(PluginRefused, match="unknown isolation"):
        process.command_for(INSTALLED, m, tmp_path, isolate="jail")
    (tmp_path / "tool.exe").write_bytes(b"")
    native = Manifest.from_json(manifest(entry="tool.exe", permissions={"subprocess": True}))
    assert process.command_for(tmp_path, native, tmp_path) == [str(tmp_path / "tool.exe")]
    with pytest.raises(PluginRefused, match="did not ask"):
        process.command_for(tmp_path, Manifest.from_json(manifest(entry="tool.exe")), tmp_path)
    with pytest.raises(PluginError, match="cannot be started"):
        process.PluginSource(tmp_path, m, command=[str(tmp_path / "missing")]).detect("x")
    with pytest.raises(PluginRefused, match="not a source"):
        plugin(kind="framework")


def test_a_connection_to_an_undeclared_address_is_refused(monkeypatch):
    from types import SimpleNamespace

    permissions = {"connections": ["http"], "network": ["*.example.com"]}
    logged: list[str] = []
    monkeypatch.setattr(manager, "audit", lambda event, plugin, **fields: logged.append(f"{event} {plugin}"))
    fake = SimpleNamespace(manifest=SimpleNamespace(id="demo", permissions=permissions))
    fake._refuse = partial(process.PluginSource._refuse, fake)
    with pytest.raises(PluginRefused, match="did not declare the address 'evil.example.org'"):
        process.PluginSource.connect(fake, Connection("c", "http", "https://evil.example.org/x", "s"))
    assert logged == ["refused demo"]
