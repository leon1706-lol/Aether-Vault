"""The Plugin Store client: what it installs, and everything it refuses."""
from __future__ import annotations

import json
import zipfile

import pytest
from av_engine import fsutil
from av_integrations.plugins import PluginRefused, manager, store, trust

from plugin_wheels import Store, manifest, wheel


@pytest.fixture
def shop(tmp_path, monkeypatch):
    monkeypatch.setattr(fsutil, "USER_CONFIG_DIR", tmp_path / "home")
    shop = Store(tmp_path / "store")
    monkeypatch.setenv("AV_STORE_URL", str(shop.folder))
    monkeypatch.setenv("AV_STORE_KEY_FILE", str(shop.key_file))
    return shop


def refused(reason: str, call, *args, **kwargs) -> PluginRefused:
    with pytest.raises(PluginRefused) as caught:
        call(*args, **kwargs)
    assert caught.value.reason == reason, caught.value.message
    return caught.value


def test_install_verify_remove(shop, tmp_path):
    shop.add(wheel(tmp_path))
    prepared = manager.prepare("example-folder")
    assert prepared.summary()["label"] == "public" and prepared.asks == {"read_paths": ["<the folder you name>"]}
    assert prepared.install() == {"id": "example-folder", "version": "0.1.0", "label": "public", "environment": False}
    assert manager.verify("example-folder") == []
    folder, found, label = manager.startable("example-folder")
    assert found.id == "example-folder" and label == "public"
    (folder / "av_plugin_example" / "__main__.py").write_text("print('other')")
    assert manager.verify("example-folder") == ["av_plugin_example/__main__.py"]
    refused("signature", manager.startable, "example-folder")
    manager.remove("example-folder")
    assert manager.installed() == {} and not (store.root() / "example-folder").exists()
    events = [json.loads(line)["event"] for line in (store.root() / "audit.ndjson").read_text().splitlines()]
    assert events == ["installed", "refused", "removed"]
    refused("compatibility", manager.remove, "example-folder")


def test_update_keeps_the_earlier_version_and_asks_for_new_rights(shop, tmp_path):
    first = wheel(tmp_path)
    second = wheel(tmp_path, manifest(version="0.2.0", permissions={"read_paths": ["<the folder you name>"],
                                                                    "network": ["example.org"]}))
    shop.add(first)
    manager.prepare("example-folder").install()
    refused("compatibility", manager.rollback, "example-folder")
    shop.serial = 2
    shop.add(first, second)
    prepared = manager.prepare("example-folder")
    assert (prepared.previous_version, prepared.asks) == ("0.1.0", {"network": ["example.org"]})
    prepared.install()
    assert manager.lock_data()["example-folder"]["version"] == "0.2.0"
    assert manager.rollback("example-folder") == "0.1.0"
    assert manager.startable("example-folder")[1].version == "0.1.0"


def test_a_lock_file_pins_version_and_hashes(shop, tmp_path):
    first, second = wheel(tmp_path), wheel(tmp_path, manifest(version="0.2.0"))
    shop.add(first, second)
    manager.prepare("example-folder", version="0.1.0").install()
    lock = manager.lock_data()
    manager.remove("example-folder")
    manager.prepare("example-folder", lock=lock).install()
    assert manager.installed()["example-folder"]["current"] == "0.1.0"
    refused("trust", manager.prepare, "example-folder", lock={})
    lock["example-folder"]["files"] = {first.name: "0" * 64}
    refused("signature", manager.prepare, "example-folder", lock=lock)
    refused("compatibility", manager.prepare, "example-folder", version="9.0")


def test_blocked_never_installs_and_switches_an_installed_one_off(shop, tmp_path):
    path = wheel(tmp_path)
    shop.add(path)
    manager.prepare("example-folder").install()
    shop.serial = 2
    shop.add(path, status="blocked", reason="sends files elsewhere")
    error = refused("trust", manager.startable, "example-folder")
    assert "sends files elsewhere" in error.message
    assert manager.installed()["example-folder"]["enabled"] is False
    refused("trust", manager.prepare, "example-folder")
    refused("trust", manager.prepare, str(path), allow_unlisted=True)


def test_a_file_that_is_not_listed_needs_the_flag(shop, tmp_path):
    path = wheel(tmp_path, manifest(id="my-own"))
    refused("trust", manager.prepare, str(path))
    prepared = manager.prepare(str(path), allow_unlisted=True)
    assert prepared.label == "unlisted"
    prepared.install()
    refused("trust", manager.prepare, "my-own")
    refused("compatibility", manager.prepare, str(tmp_path / "none.whl"), allow_unlisted=True)
    refused("compatibility", manager.prepare, str(wheel(tmp_path, manifest(id="old", sdk=">=9"), version="9")),
            allow_unlisted=True)


@pytest.mark.parametrize("extra", [{"av_cli/core.py": "x"}, {"../up.py": "x"}, {"start.pth": "import os"},
                                   {"av_plugin_example-0.1.0.data/purelib/av_sdk/x.py": "x"}])
def test_a_wheel_cannot_replace_av_or_leave_its_folder(shop, tmp_path, extra):
    refused("trust", manager.prepare, str(wheel(tmp_path, files=extra)), allow_unlisted=True)


def test_what_the_store_says_must_match_the_package(shop, tmp_path):
    path = wheel(tmp_path)
    entry = shop.add(path)
    entry["versions"][0]["permissions"] = {}
    shop.publish()
    refused("permission", manager.prepare, "example-folder")
    entry["versions"][0]["files"][0]["sha256"] = "0" * 64
    shop.publish()
    refused("signature", manager.prepare, "example-folder")
    entry["versions"][0]["files"][0]["name"] = "../x.whl"
    shop.publish()
    refused("trust", manager.prepare, "example-folder")
    entry["versions"][0]["files"] = []
    shop.publish()
    refused("compatibility", manager.prepare, "example-folder")
    entry["versions"][0]["version"] = "7.7"
    entry["versions"][0]["files"] = [{"name": path.name, "url": path.name, "sha256": _sha(path)}]
    entry["versions"][0]["permissions"] = manifest()["permissions"]
    shop.publish()
    refused("trust", manager.prepare, "example-folder")
    entry["versions"][0]["av"] = ">=99"
    shop.publish()
    refused("compatibility", manager.prepare, "example-folder")
    entry["included"] = True
    shop.publish()
    refused("compatibility", manager.prepare, "example-folder")
    refused("trust", manager.prepare, "nothing-like-it")


def _sha(path):
    import hashlib

    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_wrong_and_missing_packages(shop, tmp_path):
    two = wheel(tmp_path, files={"other/plugin.json": "{}"})
    refused("compatibility", manager.prepare, str(two), allow_unlisted=True)
    refused("compatibility", manager.prepare, str(wheel(tmp_path, {"manifest_version": 99, "version": "1"})),
            allow_unlisted=True)
    broken = tmp_path / "broken-1-py3-none-any.whl"
    broken.write_bytes(b"not a zip")
    refused("signature", manager.prepare, str(broken), allow_unlisted=True)
    large = wheel(tmp_path, files={"av_plugin_example/plugin.json": " " * 2_000_000})
    refused("trust", manager.prepare, str(large), allow_unlisted=True)


def test_framework_plugins_need_main(shop, tmp_path):
    path = wheel(tmp_path, manifest(id="my-framework", kind="framework"))
    refused("edition", manager.prepare, str(path), allow_unlisted=True, edition_allows=False)


def test_index_signature_age_and_expiry(shop, tmp_path, monkeypatch):
    shop.serial = 5
    shop.publish()
    assert store.fetch().data["serial"] == 5
    shop.serial = 4
    shop.publish()
    refused("trust", store.fetch)
    shop.serial, shop.expires = 6, 100
    shop.publish()
    refused("trust", store.fetch)
    shop.expires = 4_000_000_000
    shop.publish()
    (shop.folder / "index.sig").write_text("00" * 64)
    refused("signature", store.fetch)
    (shop.folder / "index.json").unlink()
    kept = store.fetch()
    assert kept.data["serial"] == 5 and "cannot be reached" in kept.stale
    assert store.fetch(offline=True).stale == "offline was asked for"
    (store.root() / "index.json").write_bytes(b"{}")
    refused("signature", store.fetch, offline=True)
    (store.root() / "index.json").unlink()
    refused("trust", store.fetch, offline=True)


def test_a_damaged_index_is_refused(shop):
    for content in (b"[]", b'{"schema": 2}', b'{"schema": 1, "serial": "1", "expires": 2, "plugins": []}',
                    b'{"schema": 1, "serial": 1, "expires": 2, "plugins": [{}]}'):
        with pytest.raises(PluginRefused):
            trust.open_index(content, trust.sign(shop.private, content), shop.public_hex)
    with pytest.raises(PluginRefused):
        trust.open_index(b"{}", "zz", shop.public_hex)


def test_an_oversized_answer_and_a_file_address(shop, tmp_path):
    big = tmp_path / "big"
    big.write_bytes(b"x" * 11)
    refused("signature", store.read, str(big), 10)
    assert store.read(big.as_uri(), 20) == b"x" * 11


@pytest.mark.parametrize("name, content, says", [
    ("x-1.0.data/data/Lib/site-packages/av_cli/core.py", "", "outside the Python packages"),
    ("x-1.0.data/scripts/av", "", "outside the Python packages"),
    ("x-1.0.dist-info/entry_points.txt", "[console_scripts]\nav = x:main\n", "AV's command av"),
    ("x-1.0.dist-info/entry_points.txt", "[gui_scripts]\nAV-Driver.exe = x:main\n", "AV's command av-driver"),
])
def test_a_wheel_cannot_reach_around_the_name_rules(tmp_path, name, content, says):
    wheel = tmp_path / "x-1.0-py3-none-any.whl"
    with zipfile.ZipFile(wheel, "w") as archive:
        archive.writestr(name, content)
    with pytest.raises(PluginRefused, match=says):
        manager._wheel_contents(wheel, "x")


def test_a_wheel_may_bring_modules_and_its_own_command(tmp_path):
    wheel = tmp_path / "x-1.0-py3-none-any.whl"
    with zipfile.ZipFile(wheel, "w") as archive:
        archive.writestr("x-1.0.data/purelib/x/__init__.py", "")
        archive.writestr("x-1.0.dist-info/entry_points.txt", "[console_scripts]\nx-tool = x:main\n[other]\nav = y\n")
    assert manager._wheel_contents(wheel, "x") == {}


def test_every_source_that_reads_another_tool_says_which_page_it_was_checked_against():
    from av_integrations.plugins import builtin

    own_formats = {"folder", "package", "project"}
    missing = [e["id"] for e in builtin.entries()
               if e["kind"] == "source" and e["id"] not in own_formats and not e["checked_against"]]
    assert missing == []


def test_every_built_in_entry_says_where_it_runs_and_what_it_needs():
    from av_integrations.plugins import builtin

    names = {e["id"] for e in builtin.entries()}
    assert set(builtin.NEEDS) | set(builtin.SOURCE_VERSIONS) <= names
    for entry in builtin.entries():
        assert all(entry[key] for key in ("platforms", "source_versions", "needs", "signature")), entry["id"]
