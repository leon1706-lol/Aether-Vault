"""`av plugin` as a person and an agent use it."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from av_engine import fsutil
from av_engine import editions
from click.testing import CliRunner

from plugin_wheels import Store, manifest, wheel
from python.av_engine import fsutil as tree_fsutil
from python.av_cli.main import cli


@pytest.fixture
def shop(tmp_path, monkeypatch):
    for module in (fsutil, tree_fsutil):
        monkeypatch.setattr(module, "USER_CONFIG_DIR", tmp_path / "home")
    shop = Store(tmp_path / "store")
    monkeypatch.setenv("AV_STORE_URL", str(shop.folder))
    monkeypatch.setenv("AV_STORE_KEY_FILE", str(shop.key_file))
    monkeypatch.chdir(tmp_path)
    return shop


def av(*args: str, code: int = 0, input: str | None = None) -> str:
    result = CliRunner().invoke(cli, ["plugin", *args], input=input)
    assert result.exit_code == code, (result.output, result.exception)
    return result.output


def js(*args: str, code: int = 0) -> dict:
    result = CliRunner().invoke(cli, ["--output", "json", "plugin", *args])
    assert result.exit_code == code, (result.output, result.exception)
    return json.loads(result.output.strip().splitlines()[-1])


def test_search_info_install_change_remove(shop, tmp_path):
    first = wheel(tmp_path)
    second = wheel(tmp_path, manifest(version="0.2.0", permissions={"read_paths": ["<the folder you name>"],
                                                                    "network": ["example.org"]}))
    shop.add(first, description="Reads a folder")
    assert "Public" in av("search", "reads", "folder") and "Admin · Verified" in av("search", "ollama")
    rows = js("search", "--label", "public", "--kind", "source")["data"]["plugins"]
    assert [r["id"] for r in rows] == ["example-folder"]
    assert "No plugin matches." in av("search", "zzzz")
    assert "publisher: your name" in av("info", "example-folder") and js("info", "ollama")["data"]["entry"]["included"]
    assert "no plugin is called" in av("info", "none", code=15)

    refusal = js("install", "example-folder", code=15)
    assert "--yes" in refusal["error"]["message"]
    assert "Installed example-folder 0.1.0" in av("install", "example-folder", "--yes")
    assert "permissions:" in av("info", "example-folder")
    assert "1 plugin(s) unchanged." in av("verify") and "Everything is up to date." in av("update", "--yes")
    shop.serial = 2
    shop.add(first, second, description="Reads a folder")
    out = av("update", "--yes")
    assert "NEW since 0.1.0" in out and "Updated example-folder to 0.2.0" in out
    assert "example-folder is at 0.1.0 again." in av("rollback", "example-folder")
    av("disable", "example-folder")
    assert "disabled" in av("list")
    av("enable", "example-folder")
    assert "ok  example-folder" in av("doctor")

    lock = tmp_path / "av-plugins.lock"
    av("list", "--lock", str(lock))
    av("remove", "example-folder")
    assert "Installed example-folder 0.1.0" in av("install", "--lock", str(lock), "--yes")
    assert "name a plugin" in av("install", code=15)
    lock.write_text("5")
    assert "not a lock file" in av("install", "--lock", str(lock), code=15)
    assert "not installed" in av("update", "nothing", code=15)

    installed = tmp_path / "home" / "plugins" / "example-folder" / "0.1.0" / "av_plugin_example" / "__init__.py"
    installed.write_text("changed")
    assert "changed after the install" in av("verify", code=31)
    assert "NOT example-folder" in av("doctor")
    av("remove", "example-folder")

    shop.serial = 3
    shop.add(first, second, status="blocked", reason="bad")
    assert "blocked" in av("search", "folder")
    assert "blocked" in av("install", "example-folder", "--yes", code=31)


def test_a_wheel_file_and_the_questions(shop, tmp_path, monkeypatch):
    path = wheel(tmp_path, manifest(id="my-own", publisher="Someone"))
    assert "not listed" in av("install", str(path), "--yes", code=31)
    assert "add --yes" in av("install", str(path), "--allow-unlisted", code=15)
    from python.av_areas.integrations.command import plugin as cmd_plugin

    monkeypatch.setattr(cmd_plugin, "_at_terminal", lambda: True)
    monkeypatch.setattr(cmd_plugin.click, "confirm", lambda *a, **k: False)
    out = av("install", str(path), "--allow-unlisted", code=15)
    assert "written by Someone" in out and "not in the Plugin Store" in out and "nothing was installed" in out
    monkeypatch.setattr(cmd_plugin.click, "confirm", lambda *a, **k: True)
    av("install", str(path), "--allow-unlisted")
    assert "Not listed" in av("list")


def test_enable_refuses_a_blocked_plugin(shop, tmp_path):
    path = wheel(tmp_path)
    shop.add(path)
    av("install", "example-folder", "--yes")
    shop.serial = 2
    shop.add(path, status="blocked", reason="bad")
    av("search")
    assert "blocked" in av("enable", "example-folder", code=31)


def test_lite_refuses_a_framework_plugin(shop, tmp_path, monkeypatch):
    monkeypatch.setattr(editions, "is_lite", lambda: True)
    import python.av_engine.editions as tree_editions

    monkeypatch.setattr(tree_editions, "is_lite", lambda: True)
    path = wheel(tmp_path, manifest(id="my-framework", kind="framework"))
    assert js("install", str(path), "--allow-unlisted", "--yes", code=27)["error"]["code"] == "edition_required"


def test_a_folder_that_cannot_be_read_is_an_envelope(shop, tmp_path):
    (tmp_path / "home" / "plugins").mkdir(parents=True)
    (tmp_path / "home" / "plugins" / "installed.json").write_text("not json")
    assert js("verify", code=31)["error"]["code"] == "plugin_refused"
    assert "OSError" not in av("list", "--lock", str(tmp_path / "no" / "such" / "dir.lock"), code=31)


def test_writing_a_plugin(shop, tmp_path):
    assert "a name is" in av("new", "Bad Name", code=15)
    av("new", "my-source", "--publisher", "Tester")
    assert "already there" in av("new", "my-source", code=15)
    data = json.loads((tmp_path / "my-source" / "av_plugin_my_source" / "plugin.json").read_text())
    assert (data["id"], data["publisher"]) == ("my-source", "Tester")
    assert "passed" in js("test", "my-source")["data"]["tests"]
    av("docs", "my-source")
    assert "av plugin install my-source" in (tmp_path / "my-source" / "README.md").read_text()
    (tmp_path / "my-source" / "tests" / "test_conformance.py").write_text("def test_no():\n    assert False\n")
    assert "the tests of my-source fail" in av("test", "my-source", code=15)
    shutil.rmtree(tmp_path / "my-source" / "tests")
    assert "no tests/ folder" in av("test", "my-source", code=15)
    assert "exactly one" in av("docs", str(tmp_path / "store"), code=15)
    (tmp_path / "my-source" / "av_plugin_my_source" / "plugin.json").write_text("{}")
    assert "manifest_version" in av("docs", "my-source", code=15)


def test_every_plugin_of_av_is_listed(shop):
    from av_integrations.plugins import builtin

    ids = [e["id"] for e in builtin.entries()]
    assert len(ids) == len(set(ids)) and {"git", "keras", "dagster", "lightning"} <= set(ids)
    modules = {p.stem for p in (Path(__file__).resolve().parents[2] / "python" / "av_plugins").glob("*.py")}
    assert set(builtin.AUTOMATIC) == modules - {"__init__", "_shared", "mlflow"}  # mlflow only imports
    assert all(e["description"] for e in builtin.entries())
    assert [r["id"] for r in js("search", "--kind", "workflow")["data"]["plugins"]] == sorted(
        ["airflow", "dagster", "jupyter", "prefect", "ray"])


def test_what_ships_with_av_says_what_a_listed_plugin_has_to():
    from av_integrations.plugins import builtin

    for entry in builtin.entries():
        for key in ("publisher", "label", "editions", "capabilities", "maintenance", "documentation", "tested_with",
                    "versions", "license"):
            assert entry[key], (entry["id"], key)
        assert isinstance(entry["limitations"], list)
