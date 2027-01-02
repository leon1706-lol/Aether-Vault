"""The Plugin Store: search, install, check and write plugins."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from av_core.errors import AVError
from av_engine import editions
from av_engine.fsutil import atomic_write_json
from av_integrations.plugins import PluginRefused, builtin, manager, store

from .. import contracts


def _guarded(work: Callable[[], Any]) -> Any:
    """Refusals and unreadable files become the documented codes."""
    try:
        return work()
    except PluginRefused as exc:
        if exc.reason == "edition":
            raise AVError("edition_required", editions.requirement_message(exc.message)) from exc
        hint = f"\n{exc.next_step}" if exc.next_step else ""
        raise AVError("plugin_refused", exc.message + hint, {"reason": exc.reason}) from exc
    except OSError as exc:
        raise AVError("validation", str(exc)) from exc


def _catalog(offline: bool) -> tuple[list[dict], str]:
    """AV's own plugins and the store's, and why the store part may be old or missing."""
    try:
        index = store.fetch(offline=offline)
    except PluginRefused as exc:
        if exc.reason != "trust" or not exc.message.startswith("no store index"):
            raise
        return builtin.entries(), exc.message
    manager.apply_blocks(index)
    own = {entry["id"] for entry in index.entries()}
    return index.entries() + [e for e in builtin.entries() if e["id"] not in own], index.stale


def _row(entry: dict, records: dict) -> dict:
    record = records.get(entry["id"])
    versions = [v["version"] for v in entry.get("versions", ())]
    state = "included" if entry.get("included") else (
        "" if not record else "installed" if record["enabled"] else "disabled")
    return {"id": entry["id"], "name": entry.get("name", entry["id"]), "label": entry.get("label", "public"),
            "kind": entry.get("kind", ""), "status": entry.get("status", "active"), "state": state,
            "version": record["current"] if record else (versions[-1] if versions else ""),
            "publisher": entry.get("publisher", ""), "description": entry.get("description", "")}


def search(request: contracts.SearchPlugins, context) -> dict:
    def work():
        entries, note = _catalog(request.offline)
        records = manager.installed()
        words = request.text.lower().split()
        rows = [_row(e, records) for e in entries]
        listed = {e["id"] for e in entries}
        rows += [_row({**r["versions"][r["current"]]["manifest"], "label": "unlisted", "versions": []}, records)
                 for name, r in records.items() if name not in listed]
        rows = [r for r in rows if all(w in f"{r['id']} {r['name']} {r['description']}".lower() for w in words)
                and (not request.label or r["label"] == request.label)
                and (not request.kind or r["kind"] == request.kind)
                and (not request.only_installed or r["state"] in ("installed", "disabled"))]
        return {"plugins": sorted(rows, key=lambda r: (r["label"] != "admin", r["id"])), "note": note}

    return _guarded(work)


def lock(request: contracts.LockPlugins, context) -> dict:
    data = _guarded(manager.lock_data)
    _guarded(lambda: atomic_write_json(Path(request.path), data))
    return {"lock": data, "file": request.path}


def info(request: contracts.OnePlugin, context) -> dict:
    def work():
        entries, note = _catalog(request.offline)
        record = manager.installed().get(request.plugin_id)
        entry = next((e for e in entries if e["id"] == request.plugin_id), None)
        return {"entry": entry, "installed": record, "note": note}

    found = _guarded(work)
    if found["entry"] is None and found["installed"] is None:
        raise AVError("validation", f"no plugin is called {request.plugin_id}; `av plugin search` lists them")
    return found


def _confirmed(context, prepared) -> None:
    """`context.extra["confirm"](summary)` shows what is about to be installed and says whether to go on."""
    confirm = context.extra.get("confirm")
    if confirm:
        try:
            confirm(prepared.summary())
        except BaseException:
            prepared.close()
            raise


def install(request: contracts.InstallPlugins, context) -> dict:
    locked, wanted = None, request.plugin_ids
    if request.lock_path:
        try:
            locked = dict(json.loads(Path(request.lock_path).read_text(encoding="utf-8")))
            wanted = wanted or tuple(locked)
        except (OSError, ValueError, TypeError) as exc:
            raise AVError("validation", f"{request.lock_path} is not a lock file: {exc}") from exc
    if not wanted:
        raise AVError("validation", "name a plugin, or give --lock FILE")
    done = []
    for what in wanted:
        prepared = _guarded(lambda what=what: manager.prepare(
            what, version=request.version, allow_unlisted=request.allow_unlisted, lock=locked,
            edition_allows=not editions.is_lite()))
        _confirmed(context, prepared)
        done.append(_guarded(prepared.install))
    return {"installed": done}


def update(request: contracts.UpdatePlugins, context) -> dict:
    def work():
        index = store.fetch()
        records = manager.installed()
        manager.apply_blocks(index)
        return index, records

    index, records = _guarded(work)
    done = []
    for plugin_id in request.plugin_ids or tuple(records):
        if plugin_id not in records:
            raise AVError("validation", f"{plugin_id} is not installed")
        if index.find(plugin_id) is None and not request.plugin_ids:
            continue  # installed from a file: nothing to compare with
        prepared = _guarded(lambda wanted=plugin_id: manager.prepare(wanted, index=index))
        if prepared.manifest.version == records[plugin_id]["current"]:
            prepared.close()
            continue
        _confirmed(context, prepared)
        done.append(_guarded(prepared.install))
    return {"updated": done}


def _changed(plugin_id: str, action: Callable[[], Any]) -> dict:
    return {"plugin": plugin_id, "version": _guarded(action)}


def remove(request: contracts.OnePlugin, context) -> dict:
    return _changed(request.plugin_id, lambda: manager.remove(request.plugin_id))


def enable(request: contracts.OnePlugin, context) -> dict:
    def work():
        manager.set_enabled(request.plugin_id, True)
        try:
            manager.apply_blocks(store.fetch(offline=True))
        except Exception:  # noqa: BLE001 - without a kept index there is nothing that blocks it
            pass
        if not manager.installed()[request.plugin_id]["enabled"]:
            raise PluginRefused(manager.installed()[request.plugin_id]["disabled_reason"], reason="trust")

    return _changed(request.plugin_id, work)


def disable(request: contracts.OnePlugin, context) -> dict:
    return _changed(request.plugin_id, lambda: manager.set_enabled(request.plugin_id, False, "by you"))


def rollback(request: contracts.OnePlugin, context) -> dict:
    return _changed(request.plugin_id, lambda: manager.rollback(request.plugin_id))


def verify(request: contracts.VerifyPlugins, context) -> dict:
    def work():
        names = [request.plugin_id] if request.plugin_id else manager.installed()
        changed = {name: manager.verify(name) for name in names}
        bad = sorted(name for name, files in changed.items() if files)
        if bad:
            raise PluginRefused(f"changed after the install: {', '.join(bad)}", reason="signature",
                                next_step="Remove and install them again.")
        return {"verified": sorted(changed)}

    return _guarded(work)


def doctor(request: contracts.Nothing, context) -> dict:
    def work():
        checks = []
        try:
            index = store.fetch()
        except PluginRefused as exc:
            checks.append({"check": "store", "ok": False, "detail": exc.message})
        else:
            manager.apply_blocks(index)
            checks.append({"check": "store", "ok": not index.stale,
                           "detail": index.stale or f"index {index.data['serial']} from {store.address()}"})
        for name, record in manager.installed().items():
            problems = manager.verify(name)
            if not record["enabled"]:
                problems.append(record["disabled_reason"] or "off")
            checks.append({"check": name, "ok": not problems, "detail": ", ".join(problems) or record["current"]})
        return {"checks": checks}

    return _guarded(work)


def _template() -> Path:
    import av_plugin_sdk

    package = Path(av_plugin_sdk.__file__).resolve().parent
    installed = package / "_template"
    return installed if installed.is_dir() else package.parent / "template"


def new(request: contracts.NewPlugin, context) -> dict:
    name = request.name
    if not re.fullmatch(r"[a-z][a-z0-9-]{1,63}", name):
        raise AVError("validation", "a name is lowercase letters, digits and hyphens, and starts with a letter")
    target = Path(name)
    if target.exists():
        raise AVError("validation", f"{name} is already there")
    module = "av_plugin_" + name.replace("-", "_")

    def work():
        shutil.copytree(_template(), target, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        (target / "av_plugin_example").rename(target / module)
        for path in target.rglob("*"):
            if path.is_file():
                text = path.read_text(encoding="utf-8")
                text = text.replace("av_plugin_example", module).replace("av-plugin-example", f"av-plugin-{name}")
                path.write_text(text, encoding="utf-8", newline="\n")
        manifest = target / module / "plugin.json"
        data = json.loads(manifest.read_text(encoding="utf-8"))
        data.update(id=name, name=name, publisher=request.publisher or data["publisher"])
        manifest.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8", newline="\n")

    _guarded(work)
    return {"folder": str(target.resolve()), "module": module}


def _manifest_in(folder: Path):
    from av_plugin_sdk.manifest import ManifestError, load

    found = [p for p in folder.glob("*/plugin.json")]
    if len(found) != 1:
        raise AVError("validation", f"{folder} should hold exactly one <module>/plugin.json; it holds {len(found)}")
    try:
        return load(found[0])
    except ManifestError as exc:
        raise AVError("validation", str(exc)) from exc


def run_tests(request: contracts.Folder, context) -> dict:
    where = Path(request.folder).resolve()
    manifest = _manifest_in(where)
    tests = where / "tests"
    if not tests.is_dir():
        raise AVError("validation", f"{where} has no tests/ folder with a conformance test")
    # no shell, and the folder is the person's own; `request` is the typed request, not a web request
    done = subprocess.run([sys.executable, "-m", "pytest", str(tests), "-q", "-p", "no:cacheprovider"], cwd=where,  # nosemgrep: python.django.security.injection.command.subprocess-injection.subprocess-injection
                          capture_output=True, text=True, timeout=900)
    if done.returncode:
        raise AVError("validation", f"the tests of {manifest.id} fail:\n{done.stdout[-3000:]}{done.stderr[-1000:]}")
    last = done.stdout.strip().splitlines()[-1] if done.stdout.strip() else ""
    return {"plugin": manifest.id, "passed": True, "tests": last}


def docs(request: contracts.Folder, context) -> dict:
    where = Path(request.folder).resolve()
    m = _manifest_in(where)
    permissions = "\n".join(f"- {key}: {value}" for key, value in m.permissions.items()) or "- none"
    text = (f"# {m.name}\n\nAn Aether-Vault {m.kind} plugin, version {m.version}, by {m.publisher}. Licence: {m.license}.\n\n"
            f"## Install\n\n```bash\nav plugin install {m.id}\n```\n\n## Permissions\n\n{permissions}\n\n"
            f"## Tested\n\n{', '.join(m.tested_with) or 'not stated'}.\n")
    _guarded(lambda: (where / "README.md").write_text(text, encoding="utf-8", newline="\n"))
    return {"file": str(where / "README.md")}
