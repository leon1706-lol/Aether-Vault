"""Installing, updating and removing plugins. Only the files the signed index lists are installed, each checked by its
hash, into a folder per plugin and version; the previous version stays for `rollback`."""
from __future__ import annotations

import contextlib
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from collections.abc import Mapping
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import urljoin

import av_plugin_sdk
from av_core.hashing import sha256_file
from av_engine import fsutil
from av_engine import pathsafe
from av_engine.exceptions import UnsafePathError
from av_plugin_sdk.manifest import Manifest, ManifestError, version_tuple

from ..rules.plugins import install_verdict, unmet
from . import PluginRefused, store

#: packages a plugin may never bring: AV's own
RESERVED = frozenset({"aether_core", "aether_vault", "av_areas", "av_core", "av_engine", "av_cli", "av_driver", "av_integrations", "av_plugin_sdk",
                      "av_plugins", "av_sdk", "av_server"})
FRAMEWORK_KINDS = ("framework", "workflow")  # imported by training code, so installed into the user's environment


def versions_here() -> dict[str, str]:
    from av_core._version import version

    return {"av": version, "sdk": av_plugin_sdk.__version__,
            "python": ".".join(str(part) for part in sys.version_info[:3])}


def _installed_path() -> Path:
    return store.root() / "installed.json"


def installed() -> dict[str, Any]:
    try:
        return dict(json.loads(fsutil.read_text_with_retry(_installed_path())))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as error:
        raise PluginRefused(f"{_installed_path()} cannot be read: {error}", reason="compatibility",
                            next_step="Move it aside and install the plugins again.") from error


def _save(records: Mapping[str, Any]) -> None:
    store.root().mkdir(parents=True, exist_ok=True)
    fsutil.atomic_write_json(_installed_path(), dict(records))


def audit(event: str, plugin: str, **fields: Any) -> None:
    """One line per install, update, approval, refusal and removal."""
    store.root().mkdir(parents=True, exist_ok=True)
    record = {"time": int(time.time()), "event": event, "plugin": plugin, **fields}
    with open(store.root() / "audit.ndjson", "a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(record, sort_keys=True) + "\n")
    _to_registry(record)


def _to_registry(record: Mapping[str, Any]) -> None:
    """In a repository of AV Main the registry keeps the same line. Best effort: it never stops a plugin command."""
    from av_engine import editions
    from av_engine import repo

    root = repo.find_repo_root()
    if not root or editions.is_lite() or not repo.configured_remote(repo.load_config(root)):
        return
    with contextlib.suppress(Exception):
        from av_engine.client import VaultClient

        client = VaultClient(*repo.resolve_remote(root))
        client.session.post(f"{client.server_url}/api/store/events", timeout=3,
                            json={key: str(record.get(key, "")) for key in ("event", "plugin", "version", "reason")})


def folder(plugin_id: str, version: str) -> Path:
    return store.root() / plugin_id / version


def _refuse(plugin: str, message: str, reason: str, next_step: str = "") -> PluginRefused:
    audit("refused", plugin, reason=reason, message=message)
    return PluginRefused(message, reason=reason, next_step=next_step)


def _version_of(entry: Mapping[str, Any], wanted: str, here: Mapping[str, str]) -> dict[str, Any]:
    """The asked-for version, or the newest one that fits this computer."""
    listed = sorted(entry.get("versions", ()), key=lambda v: version_tuple(v["version"]), reverse=True)
    if wanted:
        listed = [v for v in listed if v["version"] == wanted]
        if not listed:
            raise _refuse(entry["id"], f"{entry['id']} has no version {wanted}", "compatibility")
    reasons = []
    for candidate in listed:
        needs = {name: candidate[name] for name in ("av", "sdk", "python") if candidate.get(name)}
        missing = unmet(needs, here)
        platforms = candidate.get("platforms") or []
        if platforms and sys.platform not in platforms:
            missing.append("platform")
        if not missing:
            return dict(candidate)
        reasons.append(f"{candidate['version']} needs other {', '.join(missing)}")
    raise _refuse(entry["id"], f"no version of {entry['id']} runs here: {'; '.join(reasons) or 'none listed'}",
                  "compatibility", "Update AV, or ask the publisher for a version that fits.")


def check_entry(index: store.Index, plugin_id: str, *, allow_unlisted: bool = False) -> dict[str, Any] | None:
    entry = index.find(plugin_id)
    verdict = install_verdict(entry is not None, entry is not None and entry.get("status") == "blocked", allow_unlisted)
    if verdict == "blocked":
        assert entry is not None
        raise _refuse(plugin_id, f"{plugin_id} is blocked in the store: {entry.get('reason', 'no reason given')}", "trust")
    if verdict == "unlisted":
        raise _refuse(plugin_id, f"{plugin_id} is not listed in the Plugin Store", "trust",
                      "Install the file itself with --allow-unlisted if you trust where it came from.")
    return entry


def _commands(entry_points: str) -> str:
    """The first of AV's command names that a wheel wants to install as its own, or ""."""
    section = ""
    for line in entry_points.splitlines():
        line = line.strip()
        if line.startswith("["):
            section = line.strip("[] ").lower()
        elif section in ("console_scripts", "gui_scripts") and "=" in line:
            command = line.split("=", 1)[0].strip().lower().removesuffix(".exe")
            if command in ("av", "aether-vault", "pip", "python") or command.startswith(("av-", "python3", "pip3")):
                return command
    return ""


def _wheel_contents(path: Path, plugin: str) -> dict[str, bytes]:
    """Refuses wheels that could reach outside their folder or replace AV; returns the `plugin.json` files."""
    manifests: dict[str, bytes] = {}
    try:
        with zipfile.ZipFile(path) as wheel:
            for name in wheel.namelist():
                parts = list(PurePosixPath(name).parts)
                # the repository's path rules, with Windows' ones everywhere: a wheel is installed on any system
                try:
                    pathsafe.validate_rel_path(name.rstrip("/"), windows=True)
                except UnsafePathError as error:
                    raise _refuse(plugin, f"{path.name} holds the unsafe name {name!r}", "trust") from error
                if parts[0].endswith(".data") and len(parts) > 2:
                    # `data` and `scripts` land anywhere in the environment, over AV's own files or its `av` command
                    if parts[1] not in ("purelib", "platlib"):
                        raise _refuse(plugin, f"{path.name} installs {name} outside the Python packages", "trust")
                    parts = parts[2:]
                top = parts[0].split(".")[0].lower()
                if top in RESERVED and not parts[0].endswith((".dist-info", ".data")):
                    raise _refuse(plugin, f"{path.name} would replace AV's own package {top}", "trust")
                if parts[-1] == "entry_points.txt" and parts[0].endswith(".dist-info"):
                    taken = _commands(wheel.read(name).decode("utf-8", "replace"))
                    if taken:
                        raise _refuse(plugin, f"{path.name} would replace AV's command {taken}", "trust")
                if parts[-1].endswith(".pth"):
                    raise _refuse(plugin, f"{path.name} holds {name}, which would run code at every start", "trust")
                if parts[-1] == "plugin.json":
                    if wheel.getinfo(name).file_size > 1024 * 1024:
                        raise _refuse(plugin, f"{name} in {path.name} is too large", "trust")
                    manifests[name] = wheel.read(name)
    except (zipfile.BadZipFile, OSError) as error:
        raise _refuse(plugin, f"{path.name} is not a readable wheel: {error}", "signature") from error
    return manifests


def manifest_of(wheels: list[Path], plugin: str) -> Manifest:
    found = [data for wheel in wheels for data in _wheel_contents(wheel, plugin).values()]
    if len(found) != 1:
        raise _refuse(plugin, f"a plugin brings exactly one plugin.json; this one brings {len(found)}", "compatibility")
    try:
        return Manifest.from_json(json.loads(found[0]))
    except (ValueError, ManifestError) as error:
        raise _refuse(plugin, f"plugin.json is not valid: {error}", "compatibility") from error


def _download(version: Mapping[str, Any], into: Path, plugin: str) -> list[Path]:
    base = store.address()
    wheels = []
    for item in version.get("files", ()):
        name, wanted = str(item["name"]), str(item["sha256"]).lower()
        if PurePosixPath(name).name != name or "\\" in name or not name.endswith(".whl"):
            raise _refuse(plugin, f"the index names the file {name!r}, which is not a wheel name", "trust")
        url = str(item["url"])
        if "://" not in url:
            url = urljoin(base, url) if store.is_web(base) else base + url
        content = store.read(url, store.MAX_FILE)
        if hashlib.sha256(content).hexdigest() != wanted:
            raise _refuse(plugin, f"{name} does not have the hash the index lists", "signature",
                          "Do not install it. Report it to the store's owner.")
        target = into / name
        target.write_bytes(content)
        wheels.append(target)
    if not wheels:
        raise _refuse(plugin, "the index lists no file for this version", "compatibility")
    return wheels


def _pip(wheels: list[Path], target: Path | None, scratch: Path) -> None:
    requirements = scratch / "requirements.txt"
    requirements.write_text("".join(
        f"{wheel.as_uri()} --hash=sha256:{hashlib.sha256(wheel.read_bytes()).hexdigest()}\n" for wheel in wheels),
        encoding="utf-8")
    command = [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "--require-hashes", "--only-binary",
               ":all:", "--no-deps", "--no-index", "--no-compile", "-r", str(requirements)]
    if target:
        command += ["--target", str(target)]
    done = subprocess.run(command, capture_output=True, text=True, timeout=900, check=False)
    if done.returncode:
        raise PluginRefused(f"pip could not install it: {done.stderr.strip()[-500:]}", reason="compatibility")


def _file_hashes(where: Path) -> dict[str, str]:
    return {path.relative_to(where).as_posix(): sha256_file(path)
            for path in sorted(where.rglob("*")) if path.is_file() and "__pycache__" not in path.parts}


def new_permissions(before: Mapping[str, Any], after: Mapping[str, Any]) -> dict[str, Any]:
    """What `after` asks for that `before` did not."""
    added: dict[str, Any] = {}
    for key, value in after.items():
        if value is True and before.get(key) is not True:
            added[key] = True
        elif isinstance(value, list) and (extra := sorted(set(value) - set(before.get(key) or ()))):
            added[key] = extra
    return added


class Prepared:
    """Downloaded and checked, not yet installed: show it, ask, then `install()`."""

    def __init__(self, scratch: tempfile.TemporaryDirectory[str], wheels: list[Path], manifest: Manifest,
                 entry: Mapping[str, Any] | None) -> None:
        self._scratch, self.wheels, self.manifest, self.entry = scratch, wheels, manifest, entry
        old = installed().get(manifest.id)
        approved = old["versions"][old["current"]]["permissions"] if old else {}
        self.previous_version = old["current"] if old else ""
        self.asks = new_permissions(approved, manifest.permissions)
        self.label = str(entry.get("label", "public")) if entry else "unlisted"

    def summary(self) -> dict[str, Any]:
        m = self.manifest
        return {"id": m.id, "name": m.name, "version": m.version, "previous_version": self.previous_version,
                "label": self.label, "publisher": m.publisher, "license": m.license, "kind": m.kind,
                "permissions": dict(m.permissions), "new_permissions": self.asks, "tested_with": list(m.tested_with),
                "repository": (self.entry or {}).get("repository", ""),
                "files": [wheel.name for wheel in self.wheels]}

    def close(self) -> None:
        self._scratch.cleanup()

    def install(self) -> dict[str, Any]:
        m = self.manifest
        try:
            hashes = {wheel.name: hashlib.sha256(wheel.read_bytes()).hexdigest() for wheel in self.wheels}
            environment = m.kind in FRAMEWORK_KINDS
            target = None if environment else folder(m.id, m.version)
            if target:
                target.parent.mkdir(parents=True, exist_ok=True)
                fresh = target.with_name(target.name + ".new")
                shutil.rmtree(fresh, ignore_errors=True)
                _pip(self.wheels, fresh, Path(self._scratch.name))
                shutil.rmtree(target, ignore_errors=True)
                fresh.replace(target)
            else:
                _pip(self.wheels, None, Path(self._scratch.name))
            records = installed()
            old = records.get(m.id, {})
            versions = dict(old.get("versions", {}))
            versions[m.version] = {"manifest": m.to_json(), "permissions": dict(m.permissions), "files": hashes,
                                   "installed": _file_hashes(target) if target else {}, "label": self.label,
                                   "environment": environment, "time": int(time.time())}
            previous = old.get("current") if old.get("current") != m.version else old.get("previous")
            keep = {m.version, previous}
            for gone in [v for v in versions if v not in keep]:
                shutil.rmtree(folder(m.id, gone), ignore_errors=True)
                del versions[gone]
            records[m.id] = {"current": m.version, "previous": previous if previous in versions else None,
                             "enabled": True, "disabled_reason": "", "versions": versions}
            _save(records)
            audit("installed", m.id, version=m.version, label=self.label, permissions=dict(m.permissions), files=hashes)
            return {"id": m.id, "version": m.version, "label": self.label, "environment": environment}
        finally:
            self.close()


def prepare(what: str, *, version: str = "", allow_unlisted: bool = False, lock: Mapping[str, Any] | None = None,
            index: store.Index | None = None, edition_allows: bool = True) -> Prepared:
    """`what` is a store id, or a wheel file (which is unlisted). `lock` pins the version and file hashes."""
    scratch = tempfile.TemporaryDirectory(prefix="av-plugin-", ignore_cleanup_errors=True)
    try:
        here = versions_here()
        if what.endswith(".whl"):
            source = Path(what)
            if not source.is_file():
                raise PluginRefused(f"no such file: {what}", reason="compatibility")
            wheels = [Path(shutil.copy(source, scratch.name))]
            manifest = manifest_of(wheels, source.name)
            entry = None
            found = (index or _index_or_none())
            if found and found.find(manifest.id):
                check_entry(found, manifest.id)  # a blocked id stays blocked, however it arrives
            check_entry(store.Index({"plugins": []}), manifest.id, allow_unlisted=allow_unlisted)
            needs = {name: spec for name, spec in {"av": manifest.requires.get("av", ""),
                     "python": manifest.requires.get("python", ""), "sdk": manifest.sdk}.items() if spec}
            if missing := unmet(needs, here):
                raise _refuse(manifest.id, f"{manifest.id} needs other {', '.join(missing)}", "compatibility")
        else:
            index = index or store.fetch()
            entry = check_entry(index, what)
            assert entry is not None
            if entry.get("included"):
                raise PluginRefused(f"{what} is part of AV; there is nothing to install", reason="compatibility")
            pinned = (lock or {}).get(what)
            if lock is not None and pinned is None:
                raise _refuse(what, f"the lock file does not name {what}", "trust")
            chosen = _version_of(entry, pinned["version"] if pinned else version, here)
            if pinned and {f["name"]: f["sha256"] for f in chosen["files"]} != pinned["files"]:
                raise _refuse(what, f"the files of {what} {chosen['version']} differ from the lock file", "signature")
            wheels = _download(chosen, Path(scratch.name), what)
            manifest = manifest_of(wheels, what)
            if (manifest.id, manifest.version) != (what, chosen["version"]):
                raise _refuse(what, f"the package says it is {manifest.id} {manifest.version}, not {what} "
                                    f"{chosen['version']}", "trust")
            if dict(manifest.permissions) != dict(chosen.get("permissions", {})):
                raise _refuse(what, "the package asks for other permissions than the store lists", "permission")
        if manifest.kind in FRAMEWORK_KINDS and not edition_allows:
            raise PluginRefused(f"{manifest.id} is a {manifest.kind} plugin", reason="edition")
        return Prepared(scratch, wheels, manifest, entry)
    except BaseException:
        scratch.cleanup()
        raise


def _index_or_none(offline: bool = True) -> store.Index | None:
    with contextlib.suppress(PluginRefused):
        return store.fetch(offline=offline)
    return None


def _record(plugin_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
    records = installed()
    if plugin_id not in records:
        raise PluginRefused(f"{plugin_id} is not installed", reason="compatibility")
    return records, records[plugin_id]


def set_enabled(plugin_id: str, enabled: bool, reason: str = "") -> None:
    records, record = _record(plugin_id)
    record["enabled"], record["disabled_reason"] = enabled, "" if enabled else reason
    _save(records)
    audit("enabled" if enabled else "disabled", plugin_id, reason=reason)


def remove(plugin_id: str) -> None:
    records, record = _record(plugin_id)
    for version, data in record["versions"].items():
        if data.get("environment") and version == record["current"]:
            names = [name.split("-")[0] for name in data["files"]]
            subprocess.run([sys.executable, "-m", "pip", "uninstall", "--yes", *names], capture_output=True, timeout=600,
                           check=False)
    shutil.rmtree(store.root() / plugin_id, ignore_errors=True)
    del records[plugin_id]
    _save(records)
    audit("removed", plugin_id)


def rollback(plugin_id: str) -> str:
    records, record = _record(plugin_id)
    previous = record.get("previous")
    if not previous:
        raise PluginRefused(f"{plugin_id} has no earlier version", reason="compatibility")
    if record["versions"][previous].get("environment"):
        raise PluginRefused(f"{plugin_id} lives in your Python environment", reason="compatibility",
                            next_step=f"Run `av plugin install {plugin_id} --version {previous}`.")
    record["current"], record["previous"] = previous, record["current"]
    _save(records)
    audit("rolled-back", plugin_id, version=previous)
    return str(previous)


def verify(plugin_id: str) -> list[str]:
    """Installed files that were changed, added or lost since the install."""
    _, record = _record(plugin_id)
    version = record["current"]
    expected = record["versions"][version]["installed"]
    now = _file_hashes(folder(plugin_id, version)) if expected else {}
    return sorted(name for name in set(expected) | set(now) if expected.get(name) != now.get(name))


def apply_blocks(index: store.Index) -> list[str]:
    """Switches off installed plugins the index now blocks."""
    stopped = []
    for plugin_id, record in installed().items():
        entry = index.find(plugin_id)
        if entry and entry.get("status") == "blocked" and record.get("enabled"):
            set_enabled(plugin_id, False, f"blocked in the store: {entry.get('reason', 'no reason given')}")
            stopped.append(plugin_id)
    return stopped


def lock_data() -> dict[str, Any]:
    return {plugin_id: {"version": r["current"], "files": r["versions"][r["current"]]["files"]}
            for plugin_id, r in installed().items()}


def startable(plugin_id: str, *, online: bool = True) -> tuple[Path, Manifest, str]:
    """The folder and manifest of a plugin that may run now. Blocks take effect here at the latest."""
    index = _index_or_none(offline=not online)
    if index:
        apply_blocks(index)
    _, record = _record(plugin_id)
    if not record.get("enabled"):
        raise PluginRefused(f"{plugin_id} is switched off: {record.get('disabled_reason') or 'by you'}", reason="trust")
    if changed := verify(plugin_id):
        raise _refuse(plugin_id, f"files of {plugin_id} were changed after the install: {', '.join(changed[:5])}",
                      "signature", f"Run `av plugin remove {plugin_id}` and install it again.")
    version = record["current"]
    data = record["versions"][version]
    return folder(plugin_id, version), Manifest.from_json(data["manifest"]), data["label"]
