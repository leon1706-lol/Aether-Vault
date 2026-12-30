"""Small wheels and signed store folders for the plugin tests."""
from __future__ import annotations

import hashlib
import json
import zipfile
from pathlib import Path

from av_integrations.plugins import trust
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

TEMPLATE = Path(__file__).resolve().parents[2] / "packaging" / "aether-vault-plugin-sdk" / "template" / "av_plugin_example"


def manifest(**changes) -> dict:
    data = json.loads((TEMPLATE / "plugin.json").read_text(encoding="utf-8"))
    data.update(changes)
    return data


def wheel(folder: Path, data: dict | None = None, *, files: dict[str, str] | None = None, name: str = "av_plugin_example",
          version: str | None = None) -> Path:
    data = manifest() if data is None else data
    version = version or data["version"]
    contents = {f"{name}/{p.name}": p.read_text(encoding="utf-8") for p in TEMPLATE.glob("*.py")}
    contents[f"{name}/plugin.json"] = json.dumps(data)
    contents.update(files or {})
    info = f"{name}-{version}.dist-info"
    contents[f"{info}/METADATA"] = f"Metadata-Version: 2.1\nName: {name.replace('_', '-')}\nVersion: {version}\n"
    contents[f"{info}/WHEEL"] = "Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: py3-none-any\n"
    contents[f"{info}/RECORD"] = "".join(f"{p},,\n" for p in [*contents, f"{info}/RECORD"])
    path = folder / f"{name}-{version}-py3-none-any.whl"
    with zipfile.ZipFile(path, "w") as archive:
        for member, text in contents.items():
            archive.writestr(member, text)
    return path


class Store:
    """A store in a folder, signed with a key of its own."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        folder.mkdir(parents=True, exist_ok=True)
        key = Ed25519PrivateKey.generate()
        self.private = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                         serialization.NoEncryption())
        self.public_hex = key.public_key().public_bytes(serialization.Encoding.Raw,
                                                        serialization.PublicFormat.Raw).hex()
        self.key_file = folder / "key.pub"
        self.key_file.write_text(self.public_hex, encoding="ascii")
        self.serial = 1
        self.expires = 4_000_000_000
        self.plugins: list[dict] = []

    def add(self, *wheels: Path, label: str = "public", status: str = "active", **changes) -> dict:
        versions = []
        for path in wheels:
            with zipfile.ZipFile(path) as archive:
                member = next(n for n in archive.namelist() if n.endswith("plugin.json"))
                data = json.loads(archive.read(member))
            (self.folder / path.name).write_bytes(path.read_bytes())
            versions.append({"version": data["version"], "sdk": data["sdk"], "permissions": data.get("permissions", {}),
                             "files": [{"name": path.name, "url": path.name,
                                        "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}]})
        entry = {"id": data["id"], "name": data["name"], "label": label, "status": status, "kind": data["kind"],
                 "publisher": data["publisher"], "license": data["license"], "versions": versions, **changes}
        self.plugins = [p for p in self.plugins if p["id"] != entry["id"]] + [entry]
        self.publish()
        return entry

    def publish(self) -> None:
        content = json.dumps({"schema": 1, "serial": self.serial, "expires": self.expires,
                              "plugins": self.plugins}).encode()
        (self.folder / "index.json").write_bytes(content)
        (self.folder / "index.sig").write_text(trust.sign(self.private, content), encoding="ascii")
