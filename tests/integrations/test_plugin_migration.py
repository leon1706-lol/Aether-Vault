"""An installed plugin is a migration source like a built-in one."""
from __future__ import annotations

import json

import pytest
from av_cli.main import cli
from av_integrations import adapters
from av_integrations.migration import engine
from av_integrations.plugins import PluginRefused, manager
from av_plugin_sdk.context import Connection
from av_plugin_sdk.errors import Unsupported
from click.testing import CliRunner
from plugin_wheels import manifest, wheel


@pytest.fixture
def installed(tmp_path):
    manager.prepare(str(wheel(tmp_path, manifest(id="my-own", permissions={"network": ["files.example"],
                                                                          "connections": ["http"]}))),
                    allow_unlisted=True).install()


@pytest.fixture
def folder(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    (source / "a.txt").write_bytes(b"from a plugin\n")
    return source


def av(*arguments, code=0):
    result = CliRunner().invoke(cli, list(arguments))
    assert result.exit_code == code, (result.output, result.exception)
    return result.output


def test_a_migration_reads_through_an_installed_plugin(installed, folder, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert adapters.installed_sources() == ["my-own"]
    assert "my-own" in av("migrate", "sources")
    av("migrate", "from", "my-own", str(folder), "--into", str(tmp_path / "moved"), "--yes")
    record = json.loads(av("--output", "json", "migrate", "status", "--into", str(tmp_path / "moved")))
    assert record["data"]["migrations"][0]["source"]["platform"]
    assert record["data"]["migrations"][0]["state"] == "finalised"
    monkeypatch.chdir(tmp_path / "moved")
    av("checkout", "main")
    assert (tmp_path / "moved" / "a.txt").read_bytes() == b"from a plugin\n"


def test_a_switched_off_plugin_is_gone(installed, folder):
    manager.set_enabled("my-own", False, "by you")
    assert adapters.installed_sources() == []
    with pytest.raises(Unsupported):
        adapters.create("my-own")
    assert adapters.detect(str(folder))[0] == "folder"


def test_a_changed_or_broken_plugin_does_not_stop_the_others(installed, folder, monkeypatch):
    def refused(*_args, **_options):
        raise PluginRefused("changed", reason="signature")

    with monkeypatch.context() as patch:
        patch.setattr(manager, "startable", refused)
        assert adapters.detect(str(folder))[0] == "folder"
    from av_integrations.plugins import process

    def broken(self, _location):
        raise Unsupported("broken")

    monkeypatch.setattr(process.PluginSource, "detect", broken)
    assert adapters.detect(str(folder))[0] == "folder"


def test_a_plugin_is_asked_before_the_plain_folder(installed, folder, monkeypatch):
    from av_integrations.plugins import process
    from av_plugin_sdk.types import Detection

    monkeypatch.setattr(process.PluginSource, "detect", lambda self, location: Detection("folder", location))
    assert adapters.detect(str(folder))[0] == "my-own"


def test_a_sign_in_only_for_a_declared_address(installed):
    source = adapters.create("my-own")
    try:
        engine._within_permissions(source, Connection("c", "http", "https://files.example/x", "s"))
        with pytest.raises(PluginRefused, match="did not ask to reach other.example"):
            engine._within_permissions(source, Connection("c", "http", "https://other.example", "s"))
    finally:
        source.close()


def test_isolation_from_the_command_line_reaches_the_plugin(installed, folder, tmp_path, monkeypatch):
    seen = []
    from av_integrations.plugins import process

    def recorded(folder_, manifest_, private, *, isolate=""):
        seen.append(isolate)
        raise PluginRefused("no container here", reason="compatibility")

    monkeypatch.setattr(process, "command_for", recorded)
    monkeypatch.chdir(tmp_path)
    av("migrate", "from", "my-own", str(folder), "--into", str(tmp_path / "moved"), "--yes", "--isolate", "docker", code=31)
    assert seen == ["docker"] and adapters.ISOLATE.get() == ""


def test_a_plan_holds_the_plugins_files_and_refuses_others(installed, folder, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    made = engine.make_plan(str(folder), "my-own")
    assert list(made["adapter"]["files"]) == [name for name in made["adapter"]["files"] if name.endswith(".whl")]
    engine.source_for(made).close()
    made["adapter"]["files"] = {name: "0" * 64 for name in made["adapter"]["files"]}
    with pytest.raises(PluginRefused, match="other files are installed now"):
        engine.source_for(made)
