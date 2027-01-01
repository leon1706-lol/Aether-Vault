"""The same values the desktop app's Rust code is tested against (desktop/src-tauri/src), so both read one store."""
import base64
import hashlib
import json
from pathlib import Path

from python.av_engine import accounts_store
from python.av_engine import device

VECTORS = json.loads((Path(__file__).parent / "desktop_vectors.json").read_text(encoding="utf-8"))


def _bytes(name):
    return base64.b64decode(VECTORS[name])


def test_python_agrees_with_the_shared_vectors(tmp_path, monkeypatch):
    monkeypatch.setattr(accounts_store.fsutil, "USER_CONFIG_DIR", tmp_path)
    (tmp_path / "device.key").write_bytes(_bytes("device_key"))
    name, pin = VECTORS["name"], VECTORS["pin"]
    assert accounts_store._stay_key() == _bytes("stay_key") and accounts_store._pin_key(pin) == _bytes("pin_key")
    for wrapped, key in (("wrapped_stay", "stay_key"), ("wrapped_pin", "pin_key")):
        assert accounts_store._open(_bytes(key), VECTORS[wrapped], name) == _bytes("wrap_key")
    assert json.loads(accounts_store._open(_bytes("wrap_key"), VECTORS["tokens"], name)) == VECTORS["payload"]
    assert hashlib.scrypt(pin.encode(), salt=_bytes("pin_salt"), n=2 ** 14, r=8, p=1) == _bytes("pin_hash")
    assert device._hashed(VECTORS["device_input"]) == VECTORS["device_hash"]


def test_every_system_the_release_builds_gets_an_updater_bundle():
    """macOS makes its updater archive from the `app` target only; `dmg` alone leaves `latest.json` without macOS."""
    import json
    from pathlib import Path

    config = json.loads((Path(__file__).resolve().parent.parent / "desktop" / "src-tauri" / "tauri.conf.json").read_text(encoding="utf-8"))
    bundle = config["bundle"]
    assert bundle["createUpdaterArtifacts"] and {"app", "dmg", "nsis", "appimage"} <= set(bundle["targets"])
