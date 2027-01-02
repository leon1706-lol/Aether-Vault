"""The opt-in path of `av fetch` through the Driver's transfer engine."""
from __future__ import annotations

import hashlib

from av_engine import sync
from av_engine.client import VaultClient
from av_driver.io import cli_bridge
from av_sdk import storage
from tests.driver.core.test_storage_contract import stub, vault  # noqa: F401 - fixtures


def test_the_bridge_downloads_verifies_and_leaves_no_staging(vault, stub, tmp_path):  # noqa: F811
    snap = storage.open_repository(vault).resolve("HEAD")
    pieces = {p.digest: p.size for p in snap.files["weights.bin"].pieces}
    objects = tmp_path / "objects"
    done = cli_bridge.download(VaultClient(stub.url), objects, pieces)
    assert done == set(pieces)
    for digest in pieces:
        assert hashlib.sha256((objects / digest[:2] / digest[2:]).read_bytes()).hexdigest() == digest
    assert not (objects / ".driver-staging").exists()


def test_damaged_bytes_never_land(vault, stub, tmp_path):  # noqa: F811
    snap = storage.open_repository(vault).resolve("HEAD")
    pieces = {p.digest: p.size for p in snap.files["weights.bin"].pieces}
    stub.flip_byte_in.update(pieces)
    objects = tmp_path / "objects"
    assert cli_bridge.download(VaultClient(stub.url), objects, pieces) == set()
    assert not [p for p in objects.rglob("*") if p.is_file()]


def test_the_cli_uses_the_engine_only_when_asked(vault, stub, monkeypatch):  # noqa: F811
    from av_cli.core import load_config, save_config

    snap = storage.open_repository(vault).resolve("HEAD")
    wanted = [("weights.bin", p.digest, p.size) for p in snap.files["weights.bin"].pieces]
    assert sync._fetch_with_driver_engine(vault, VaultClient(stub.url), wanted) == set()
    cfg = load_config(vault)
    cfg["io_use_for_cli"] = True
    save_config(vault, cfg)
    assert sync._fetch_with_driver_engine(vault, VaultClient(stub.url), []) == set()
    calls = []
    monkeypatch.setattr(cli_bridge, "download", lambda client, objects, pieces: calls.append(pieces) or set(pieces))
    assert sync._fetch_with_driver_engine(vault, VaultClient(stub.url), wanted) == {h for _r, h, _s in wanted}
    assert calls and set(calls[0]) == {h for _r, h, _s in wanted}
    import av_driver.io

    monkeypatch.delattr(av_driver.io, "cli_bridge")
    monkeypatch.setitem(__import__("sys").modules, "av_driver.io.cli_bridge", None)  # the Driver is not installed
    assert sync._fetch_with_driver_engine(vault, VaultClient(stub.url), wanted) == set()


def test_the_driver_setting_turns_it_on_too(tmp_path, monkeypatch):
    from av_engine import sync

    (tmp_path / ".av").mkdir()
    (tmp_path / ".av" / "config").write_text("{}", encoding="utf-8")
    monkeypatch.setenv("AV_DRIVER_HOME", str(tmp_path / "driver"))
    assert not sync._driver_engine_wanted(tmp_path)
    (tmp_path / "driver").mkdir()
    (tmp_path / "driver" / "config.json").write_text('{"settings": {"io.use_for_cli": true}}', encoding="utf-8")
    assert sync._driver_engine_wanted(tmp_path)
