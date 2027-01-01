"""`av plugin`: the Plugin Store from the command line."""
from __future__ import annotations

import subprocess
import sys

from .core import *  # noqa: F401,F403 -- shared prelude (stdlib + helpers)
from .core import current_output_mode, emit_json, fail


def _guard(action):
    """Refusals and unreadable files become the usual error envelope."""
    from av_integrations.plugins import PluginRefused

    try:
        return action()
    except PluginRefused as exc:
        if exc.reason == "edition":
            from av_engine import editions

            fail(None, "edition_required", editions.requirement_message(exc.message), command="plugin")
        hint = f"\n{exc.next_step}" if exc.next_step else ""
        fail(None, "plugin_refused", exc.message + hint, command="plugin", data={"reason": exc.reason})
    except OSError as exc:
        fail(None, "validation", str(exc), command="plugin")


def _show(data, text) -> None:
    if current_output_mode() == "json":
        emit_json(None, "plugin", data)
    else:
        text()


def _catalog(offline: bool) -> tuple[list[dict], str]:
    """AV's own plugins and the store's, and why the store part may be old or missing."""
    from av_integrations.plugins import PluginRefused, builtin, manager, store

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


_LABELS = {"admin": "Admin · Verified", "public": "Public", "unlisted": "Not listed"}


def _print_rows(rows: list[dict], note: str) -> None:
    for row in rows:
        label = _LABELS.get(row["label"], "Public")
        flag = f" [{row['status']}]" if row["status"] != "active" else ""
        click.echo(f"{row['id']:<20} {row['version']:<10} {label:<17} {row['state']:<10}{flag} {row['description'][:60]}")
    if not rows:
        click.echo("No plugin matches.")
    if note:
        click.echo(f"Note: {note}", err=True)


@click.group()
def plugin() -> None:
    """Plugins: search the store, install, check and write them."""


def _search(text: str, label: str, kind: str, only_installed: bool, offline: bool) -> None:
    from av_integrations.plugins import manager

    def work():
        entries, note = _catalog(offline)
        records = manager.installed()
        words = text.lower().split()
        rows = [_row(e, records) for e in entries]
        listed = {e["id"] for e in entries}
        rows += [_row({**r["versions"][r["current"]]["manifest"], "label": "unlisted", "versions": []}, records)
                 for name, r in records.items() if name not in listed]
        rows = [r for r in rows if all(w in f"{r['id']} {r['name']} {r['description']}".lower() for w in words)
                and (not label or r["label"] == label) and (not kind or r["kind"] == kind)
                and (not only_installed or r["state"] in ("installed", "disabled"))]
        return sorted(rows, key=lambda r: (r["label"] != "admin", r["id"])), note

    rows, note = _guard(work)
    _show({"plugins": rows, "note": note}, lambda: _print_rows(rows, note))


@plugin.command("list")
@click.option("--lock", "lock_file", type=click.Path(dir_okay=False), help="Write the installed versions and file hashes here.")
def plugin_list(lock_file) -> None:
    """The installed plugins."""
    from av_integrations.plugins import manager

    from av_engine.fsutil import atomic_write_json

    if lock_file:
        data = _guard(manager.lock_data)
        _guard(lambda: atomic_write_json(Path(lock_file), data))
        _show({"lock": data, "file": lock_file}, lambda: click.echo(f"Wrote {len(data)} plugin(s) to {lock_file}"))
        return
    _search("", "", "", True, True)


@plugin.command("search")
@click.argument("text", nargs=-1)
@click.option("--label", type=click.Choice(["admin", "public"]), help="Only Admin · Verified or only Public plugins.")
@click.option("--kind", type=click.Choice(["source", "destination", "storage", "framework", "workflow"]))
@click.option("--offline", is_flag=True, help="Use the kept copy of the store.")
def plugin_search(text, label, kind, offline) -> None:
    """Search the Plugin Store."""
    _search(" ".join(text), label or "", kind or "", False, offline)


@plugin.command("info")
@click.argument("plugin_id")
@click.option("--offline", is_flag=True, help="Use the kept copy of the store.")
def plugin_info(plugin_id, offline) -> None:
    """Everything the store says about one plugin, and what is installed."""
    from av_integrations.plugins import manager

    def work():
        entries, note = _catalog(offline)
        record = manager.installed().get(plugin_id)
        entry = next((e for e in entries if e["id"] == plugin_id), None)
        return entry, record, note

    entry, record, note = _guard(work)
    if entry is None and record is None:
        fail(None, "validation", f"no plugin is called {plugin_id}; `av plugin search` lists them", command="plugin")
    data = {"entry": entry, "installed": record, "note": note}

    def text() -> None:
        for key, value in (entry or {}).items():
            if key != "versions":
                click.echo(f"{key}: {value}")
        for version in (entry or {}).get("versions", ()):
            details = ", ".join(f"{k} {v}" for k, v in version.items() if k not in ("version", "files"))
            click.echo(f"version {version['version']} {details}".rstrip())
        if record:
            current = record["versions"][record["current"]]
            click.echo(f"installed: {record['current']} ({'on' if record['enabled'] else record['disabled_reason'] or 'off'})")
            click.echo(f"permissions: {current['permissions']}")

    _show(data, text)


def _at_terminal() -> bool:
    from . import ui

    return ui.can_ask()


def _confirm(prepared, yes: bool) -> None:
    summary = prepared.summary()
    if current_output_mode() != "json":
        label = _LABELS[summary["label"] if summary["label"] in _LABELS else "public"]
        click.echo(f"{summary['name']} {summary['version']} ({label})")
        click.echo(f"  publisher: {summary['publisher']}   licence: {summary['license']}")
        click.echo(f"  permissions: {summary['permissions'] or 'none'}")
        if summary["previous_version"] and summary["new_permissions"]:
            click.echo(f"  NEW since {summary['previous_version']}: {summary['new_permissions']}")
        if summary["label"] != "admin":
            click.echo(f"  This plugin is written by {summary['publisher']}, not by Aether-Vault.")
        if summary["label"] == "unlisted":
            click.echo("  It is not in the Plugin Store, so nothing about it was checked.")
    if yes:
        return
    if current_output_mode() == "json" or not _at_terminal():
        prepared.close()
        fail(None, "validation", "installing needs a confirmation: add --yes after reading `av plugin info`",
             command="plugin", data={"plugin": summary})
    if not click.confirm("Install it?"):
        prepared.close()
        fail(None, "validation", "nothing was installed", command="plugin")


def _install(what: str, version: str, allow_unlisted: bool, lock, yes: bool) -> dict:
    from av_integrations.plugins import manager

    from av_engine import editions

    prepared = _guard(lambda: manager.prepare(what, version=version, allow_unlisted=allow_unlisted, lock=lock,
                                              edition_allows=not editions.is_lite()))
    _confirm(prepared, yes)
    return _guard(prepared.install)


@plugin.command("install")
@click.argument("plugin_ids", nargs=-1)
@click.option("--version", default="", help="This version instead of the newest one that fits.")
@click.option("--lock", "lock_file", type=click.Path(exists=True, dir_okay=False),
              help="Exactly the versions and files of a lock file.")
@click.option("--allow-unlisted", is_flag=True, help="Allow a wheel file that the store does not list.")
@click.option("--yes", is_flag=True, help="Do not ask.")
def plugin_install(plugin_ids, version, lock_file, allow_unlisted, yes) -> None:
    """Install plugins from the store, from a lock file, or from a wheel file."""
    import json

    lock = None
    if lock_file:
        try:
            lock = dict(json.loads(Path(lock_file).read_text(encoding="utf-8")))
            plugin_ids = plugin_ids or tuple(lock)
        except (OSError, ValueError, TypeError) as exc:
            fail(None, "validation", f"{lock_file} is not a lock file: {exc}", command="plugin")
    if not plugin_ids:
        fail(None, "validation", "name a plugin, or give --lock FILE", command="plugin")
    done = [_install(what, version, allow_unlisted, lock, yes) for what in plugin_ids]

    def text() -> None:
        for item in done:
            where = "your Python environment" if item["environment"] else "its own folder"
            click.echo(f"Installed {item['id']} {item['version']} into {where}.")

    _show({"installed": done}, text)


@plugin.command("update")
@click.argument("plugin_ids", nargs=-1)
@click.option("--yes", is_flag=True, help="Do not ask.")
def plugin_update(plugin_ids, yes) -> None:
    """Update installed plugins to the newest version that fits."""
    from av_integrations.plugins import manager, store

    def work():
        index = store.fetch()
        records = manager.installed()
        manager.apply_blocks(index)
        return index, records

    index, records = _guard(work)
    done = []
    for plugin_id in plugin_ids or tuple(records):
        if plugin_id not in records:
            fail(None, "validation", f"{plugin_id} is not installed", command="plugin")
        if index.find(plugin_id) is None and not plugin_ids:
            continue  # installed from a file: nothing to compare with
        prepared = _guard(lambda wanted=plugin_id: manager.prepare(wanted, index=index))
        if prepared.manifest.version == records[plugin_id]["current"]:
            prepared.close()
            continue
        _confirm(prepared, yes)
        done.append(_guard(prepared.install))
    _show({"updated": done}, lambda: click.echo("\n".join(f"Updated {d['id']} to {d['version']}" for d in done)
                                                  or "Everything is up to date."))


def _change(plugin_id: str, action, said: str) -> None:
    result = _guard(action)
    _show({"plugin": plugin_id, "version": result}, lambda: click.echo(said.format(plugin_id, result)))


@plugin.command("remove")
@click.argument("plugin_id")
def plugin_remove(plugin_id) -> None:
    """Remove a plugin and its files."""
    from av_integrations.plugins import manager

    _change(plugin_id, lambda: manager.remove(plugin_id), "Removed {}.")


@plugin.command("enable")
@click.argument("plugin_id")
def plugin_enable(plugin_id) -> None:
    """Switch a disabled plugin on again."""
    from av_integrations.plugins import manager, store

    def work():
        manager.set_enabled(plugin_id, True)
        try:
            manager.apply_blocks(store.fetch(offline=True))
        except Exception:  # noqa: BLE001 - without a kept index there is nothing that blocks it
            pass
        if not manager.installed()[plugin_id]["enabled"]:
            from av_integrations.plugins import PluginRefused

            raise PluginRefused(manager.installed()[plugin_id]["disabled_reason"], reason="trust")

    _change(plugin_id, work, "Enabled {}.")


@plugin.command("disable")
@click.argument("plugin_id")
def plugin_disable(plugin_id) -> None:
    """Switch a plugin off and keep its files."""
    from av_integrations.plugins import manager

    _change(plugin_id, lambda: manager.set_enabled(plugin_id, False, "by you"), "Disabled {}.")


@plugin.command("rollback")
@click.argument("plugin_id")
def plugin_rollback(plugin_id) -> None:
    """Go back to the version installed before."""
    from av_integrations.plugins import manager

    _change(plugin_id, lambda: manager.rollback(plugin_id), "{} is at {} again.")


@plugin.command("verify")
@click.argument("plugin_id", required=False)
def plugin_verify(plugin_id) -> None:
    """Check that installed files are still the ones that were installed."""
    from av_integrations.plugins import PluginRefused, manager

    def work():
        return {name: manager.verify(name) for name in ([plugin_id] if plugin_id else manager.installed())}

    changed = _guard(work)
    bad = {name: files for name, files in changed.items() if files}
    if bad:
        _guard(lambda: _raise(PluginRefused(f"changed after the install: {', '.join(sorted(bad))}", reason="signature",
                                            next_step="Remove and install them again.")))
    _show({"verified": sorted(changed)}, lambda: click.echo(f"{len(changed)} plugin(s) unchanged."))


def _raise(error: Exception) -> None:
    raise error


@plugin.command("doctor")
def plugin_doctor() -> None:
    """The store, the installed plugins and what is wrong with them."""
    from av_integrations.plugins import PluginRefused, manager, store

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
        return checks

    checks = _guard(work)
    _show({"checks": checks}, lambda: [click.echo(f"{'ok ' if c['ok'] else 'NOT'} {c['check']}: {c['detail']}") for c in checks])


def _template() -> Path:
    import av_plugin_sdk

    package = Path(av_plugin_sdk.__file__).resolve().parent
    installed = package / "_template"
    return installed if installed.is_dir() else package.parent / "template"


@plugin.command("new")
@click.argument("name")
@click.option("--publisher", default="", help="Your name, as the store will show it.")
def plugin_new(name, publisher) -> None:
    """Start a plugin of your own from the template, in a new folder NAME."""
    import json
    import re
    import shutil

    if not re.fullmatch(r"[a-z][a-z0-9-]{1,63}", name):
        fail(None, "validation", "a name is lowercase letters, digits and hyphens, and starts with a letter", command="plugin")
    target = Path(name)
    if target.exists():
        fail(None, "validation", f"{name} is already there", command="plugin")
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
        data.update(id=name, name=name, publisher=publisher or data["publisher"])
        manifest.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8", newline="\n")

    _guard(work)
    _show({"folder": str(target.resolve()), "module": module},
          lambda: click.echo(f"Created {name}/. Next: cd {name} && pip install -e . && av plugin test ."))


def _manifest_in(folder: Path):
    from av_plugin_sdk.manifest import ManifestError, load

    found = [p for p in folder.glob("*/plugin.json")]
    if len(found) != 1:
        fail(None, "validation", f"{folder} should hold exactly one <module>/plugin.json; it holds {len(found)}", command="plugin")
    try:
        return load(found[0])
    except ManifestError as exc:
        fail(None, "validation", str(exc), command="plugin")


@plugin.command("test")
@click.argument("folder", type=click.Path(exists=True, file_okay=False), default=".")
def plugin_test(folder) -> None:
    """Check the manifest of a plugin and run its conformance tests."""
    where = Path(folder).resolve()
    manifest = _manifest_in(where)
    tests = where / "tests"
    if not tests.is_dir():
        fail(None, "validation", f"{where} has no tests/ folder with a conformance test", command="plugin")
    done = subprocess.run([sys.executable, "-m", "pytest", str(tests), "-q", "-p", "no:cacheprovider"], cwd=where,
                          capture_output=True, text=True, timeout=900)
    if done.returncode:
        fail(None, "validation", f"the tests of {manifest.id} fail:\n{done.stdout[-3000:]}{done.stderr[-1000:]}", command="plugin")
    last = done.stdout.strip().splitlines()[-1] if done.stdout.strip() else ""
    _show({"plugin": manifest.id, "passed": True, "tests": last}, lambda: click.echo(f"{manifest.id}: {last}"))


@plugin.command("docs")
@click.argument("folder", type=click.Path(exists=True, file_okay=False), default=".")
def plugin_docs(folder) -> None:
    """Write the plugin's README.md from its manifest."""
    where = Path(folder).resolve()
    m = _manifest_in(where)
    permissions = "\n".join(f"- {key}: {value}" for key, value in m.permissions.items()) or "- none"
    text = (f"# {m.name}\n\nAn Aether-Vault {m.kind} plugin, version {m.version}, by {m.publisher}. Licence: {m.license}.\n\n"
            f"## Install\n\n```bash\nav plugin install {m.id}\n```\n\n## Permissions\n\n{permissions}\n\n"
            f"## Tested\n\n{', '.join(m.tested_with) or 'not stated'}.\n")
    _guard(lambda: (where / "README.md").write_text(text, encoding="utf-8", newline="\n"))
    _show({"file": str(where / "README.md")}, lambda: click.echo(f"Wrote {where / 'README.md'}"))
