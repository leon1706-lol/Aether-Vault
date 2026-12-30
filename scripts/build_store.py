#!/usr/bin/env python3
"""Checks `store/` and writes the signed Plugin Store index.

    python scripts/build_store.py --check
    python scripts/build_store.py --out site          # signs with $AV_STORE_SIGNING_KEY, else an unsigned preview
    python scripts/build_store.py --keygen            # once, by the owner
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for extra in (ROOT / "python", ROOT / "packaging" / "aether-vault-plugin-sdk"):
    sys.path.insert(0, str(extra))

from av_integrations.plugins import trust  # noqa: E402
from av_plugin_sdk.manifest import ID_PATTERN, KINDS, PERMISSION_KEYS, ManifestError, version_tuple  # noqa: E402

LIFETIME = 30 * 24 * 3600
STATUSES = ("active", "deprecated", "blocked")
TEXTS = ("id", "name", "description", "label", "kind", "publisher", "license", "repository", "status", "added")
_HASH = re.compile(r"[0-9a-f]{64}\Z")


def _version_problems(where: str, version: object) -> list[str]:
    if not isinstance(version, dict):
        return [f"{where}: a version is an object"]
    problems = []
    try:
        version_tuple(str(version.get("version", "")))
    except ManifestError as error:
        problems.append(f"{where}: {error}")
    unknown = sorted(set(version.get("permissions", {})) - set(PERMISSION_KEYS))
    if unknown:
        problems.append(f"{where}: unknown permissions {', '.join(unknown)}")
    for key in ("attested", "rebuilt"):
        if not isinstance(version.get(key, False), bool):
            problems.append(f"{where}: {key} is true or false")
    if not version.get("sdk"):
        problems.append(f"{where}: sdk range missing")
    files = version.get("files") or []
    if not files:
        problems.append(f"{where}: no files")
    for item in files:
        name, url = str(item.get("name", "")), str(item.get("url", ""))
        if not re.fullmatch(r"[A-Za-z0-9_.+-]+\.whl", name):
            problems.append(f"{where}: {name!r} is not a wheel file name")
        if not url.startswith("https://"):
            problems.append(f"{where}: the address of {name} must start with https://")
        if not _HASH.match(str(item.get("sha256", ""))):
            problems.append(f"{where}: {name} needs its SHA-256")
    return problems


def check(folder: Path, taken: set[str]) -> tuple[list[dict], list[str]]:
    """Every entry and everything wrong with it; `taken` are the ids of AV's own plugins."""
    problems: list[str] = []
    try:
        admins = set(json.loads((folder / "admin.json").read_text(encoding="utf-8"))["ids"])
    except (OSError, ValueError, KeyError, TypeError) as error:
        return [], [f"admin.json cannot be read: {error}"]
    entries = []
    for path in sorted((folder / "plugins").glob("*.json")):
        where = f"plugins/{path.name}"
        try:
            entry = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(entry, dict):
                raise ValueError("an entry is an object")
        except (OSError, ValueError) as error:
            problems.append(f"{where}: {error}")
            continue
        missing = [key for key in TEXTS if not isinstance(entry.get(key), str) or not entry[key].strip()]
        if missing:
            problems.append(f"{where}: missing {', '.join(missing)}")
            continue
        if entry["id"] != path.stem or not ID_PATTERN.match(entry["id"]):
            problems.append(f"{where}: the id must be the file name, lowercase letters, digits and hyphens")
        if entry["id"] in taken:
            problems.append(f"{where}: {entry['id']} is the id of one of AV's own plugins")
        if entry["label"] not in ("admin", "public"):
            problems.append(f"{where}: label is admin or public")
        if entry["label"] == "admin" and entry["id"] not in admins:
            problems.append(f"{where}: only the ids in admin.json may be labelled admin")
        if entry["kind"] not in KINDS:
            problems.append(f"{where}: kind is one of {', '.join(KINDS)}")
        if entry["status"] not in STATUSES:
            problems.append(f"{where}: status is one of {', '.join(STATUSES)}")
        if entry["status"] == "blocked" and not entry.get("reason"):
            problems.append(f"{where}: a block needs a reason")
        if not entry["repository"].startswith("https://"):
            problems.append(f"{where}: the repository address must start with https://")
        if entry.get("included"):
            problems.append(f"{where}: only AV's own code can be included")
        for version in entry.get("versions") or []:
            problems += _version_problems(where, version)
        if not entry.get("versions"):
            problems.append(f"{where}: no versions")
        entries.append(entry)
    return entries, problems


def index_bytes(entries: list[dict], serial: int, now: int) -> bytes:
    data = {"schema": trust.INDEX_SCHEMA, "serial": serial, "expires": now + LIFETIME, "plugins": entries}
    return (json.dumps(data, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")


def keygen(private: Path, public: Path) -> None:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    key = Ed25519PrivateKey.generate()
    private.parent.mkdir(parents=True, exist_ok=True)
    with open(private, "xb") as handle:  # never over an existing key
        handle.write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                       serialization.NoEncryption()))
    os.chmod(private, 0o600)
    raw = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    public.write_bytes(raw.hex().encode("ascii") + b"\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--store", type=Path, default=ROOT / "store")
    parser.add_argument("--out", type=Path, help="The site folder; the index goes into its store/ folder.")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--keygen", action="store_true")
    parser.add_argument("--key-file", type=Path, default=Path.home() / ".aether-vault" / "owner" / "store.key")
    parser.add_argument("--serial", type=int, help="Defaults to the time, so that every build is newer.")
    args = parser.parse_args(argv)
    if args.keygen:
        if args.key_file.exists():
            print(f"{args.key_file} is already there; nothing was changed", file=sys.stderr)
            return 1
        keygen(args.key_file, trust.KEY_PATH)
        print(f"Private key: {args.key_file} (keep a backup). Public key: {trust.KEY_PATH}")
        return 0

    from av_integrations.plugins import builtin

    own = builtin.entries()
    entries, problems = check(args.store, {entry["id"] for entry in own})
    for problem in problems:
        print(problem, file=sys.stderr)
    if problems:
        return 1
    if args.check or not args.out:
        print(f"store: {len(entries)} listed plugin(s), {len(own)} included, no problems")
        return 0
    now = int(time.time())
    content = index_bytes(entries + own, args.serial or now, now)
    target = args.out / "store"
    target.mkdir(parents=True, exist_ok=True)
    (target / "index.json").write_bytes(content)
    secret = os.environ.get("AV_STORE_SIGNING_KEY", "")
    if secret:
        signature = trust.sign(secret.encode(), content)
        trust.open_index(content, signature)  # the shipped public key must accept it
        (target / "index.sig").write_bytes(signature.encode("ascii"))
        print(f"store: signed index with {len(entries) + len(own)} plugins")
    else:
        (target / "index.sig").unlink(missing_ok=True)
        print("store: unsigned preview (no AV_STORE_SIGNING_KEY); clients refuse it")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
