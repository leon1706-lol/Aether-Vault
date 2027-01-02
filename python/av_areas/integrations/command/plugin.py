"""`av plugin`: the Plugin Store from the command line."""
from __future__ import annotations

import click

from av_cli import frame, output
from av_cli.core import current_output_mode, fail

from .. import area, contracts

_LABELS = {"admin": "Admin · Verified", "public": "Public", "unlisted": "Not listed"}


def _at_terminal() -> bool:
    from av_cli import ui

    return ui.can_ask()


def _run(operation, request, **hooks):
    return frame.run(operation, request, command="plugin", **hooks)


def _show(data, text) -> None:
    if not output.finish("plugin", data):
        text()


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


def _search(request: contracts.SearchPlugins) -> None:
    found = _run(area.SEARCH_PLUGINS, request)
    _show(found, lambda: _print_rows(found["plugins"], found["note"]))


@plugin.command("list")
@click.option("--lock", "lock_file", type=click.Path(dir_okay=False), help="Write the installed versions and file hashes here.")
def plugin_list(lock_file) -> None:
    """The installed plugins."""
    if lock_file:
        made = _run(area.LOCK_PLUGINS, contracts.LockPlugins(lock_file))
        _show(made, lambda: click.echo(f"Wrote {len(made['lock'])} plugin(s) to {lock_file}"))
        return
    _search(contracts.SearchPlugins(only_installed=True, offline=True))


@plugin.command("search")
@click.argument("text", nargs=-1)
@click.option("--label", type=click.Choice(["admin", "public"]), help="Only Admin · Verified or only Public plugins.")
@click.option("--kind", type=click.Choice(["source", "destination", "storage", "framework", "workflow"]))
@click.option("--offline", is_flag=True, help="Use the kept copy of the store.")
def plugin_search(text, label, kind, offline) -> None:
    """Search the Plugin Store."""
    _search(contracts.SearchPlugins(" ".join(text), label or "", kind or "", False, offline))


@plugin.command("info")
@click.argument("plugin_id")
@click.option("--offline", is_flag=True, help="Use the kept copy of the store.")
def plugin_info(plugin_id, offline) -> None:
    """Everything the store says about one plugin, and what is installed."""
    data = _run(area.PLUGIN_INFO, contracts.OnePlugin(plugin_id, offline))
    entry, record = data["entry"], data["installed"]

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


def _confirm(yes: bool):
    """What is shown before an install, and the question."""
    def confirm(summary: dict) -> None:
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
            fail(None, "validation", "installing needs a confirmation: add --yes after reading `av plugin info`",
                 command="plugin", data={"plugin": summary})
        if not click.confirm("Install it?"):
            fail(None, "validation", "nothing was installed", command="plugin")

    return confirm


@plugin.command("install")
@click.argument("plugin_ids", nargs=-1)
@click.option("--version", default="", help="This version instead of the newest one that fits.")
@click.option("--lock", "lock_file", type=click.Path(exists=True, dir_okay=False),
              help="Exactly the versions and files of a lock file.")
@click.option("--allow-unlisted", is_flag=True, help="Allow a wheel file that the store does not list.")
@click.option("--yes", is_flag=True, help="Do not ask.")
def plugin_install(plugin_ids, version, lock_file, allow_unlisted, yes) -> None:
    """Install plugins from the store, from a lock file, or from a wheel file."""
    request = contracts.InstallPlugins(plugin_ids, version, lock_file, allow_unlisted)
    done = _run(area.INSTALL_PLUGINS, request, confirm=_confirm(yes))

    def text() -> None:
        for item in done["installed"]:
            where = "your Python environment" if item["environment"] else "its own folder"
            click.echo(f"Installed {item['id']} {item['version']} into {where}.")

    _show(done, text)


@plugin.command("update")
@click.argument("plugin_ids", nargs=-1)
@click.option("--yes", is_flag=True, help="Do not ask.")
def plugin_update(plugin_ids, yes) -> None:
    """Update installed plugins to the newest version that fits."""
    done = _run(area.UPDATE_PLUGINS, contracts.UpdatePlugins(plugin_ids), confirm=_confirm(yes))
    _show(done, lambda: click.echo("\n".join(f"Updated {d['id']} to {d['version']}" for d in done["updated"])
                                   or "Everything is up to date."))


def _change(operation, plugin_id: str, said: str) -> None:
    done = _run(operation, contracts.OnePlugin(plugin_id))
    _show(done, lambda: click.echo(said.format(plugin_id, done["version"])))


@plugin.command("remove")
@click.argument("plugin_id")
def plugin_remove(plugin_id) -> None:
    """Remove a plugin and its files."""
    _change(area.REMOVE_PLUGIN, plugin_id, "Removed {}.")


@plugin.command("enable")
@click.argument("plugin_id")
def plugin_enable(plugin_id) -> None:
    """Switch a disabled plugin on again."""
    _change(area.ENABLE_PLUGIN, plugin_id, "Enabled {}.")


@plugin.command("disable")
@click.argument("plugin_id")
def plugin_disable(plugin_id) -> None:
    """Switch a plugin off and keep its files."""
    _change(area.DISABLE_PLUGIN, plugin_id, "Disabled {}.")


@plugin.command("rollback")
@click.argument("plugin_id")
def plugin_rollback(plugin_id) -> None:
    """Go back to the version installed before."""
    _change(area.ROLLBACK_PLUGIN, plugin_id, "{} is at {} again.")


@plugin.command("verify")
@click.argument("plugin_id", required=False)
def plugin_verify(plugin_id) -> None:
    """Check that installed files are still the ones that were installed."""
    done = _run(area.VERIFY_PLUGINS, contracts.VerifyPlugins(plugin_id))
    _show(done, lambda: click.echo(f"{len(done['verified'])} plugin(s) unchanged."))


@plugin.command("doctor")
def plugin_doctor() -> None:
    """The store, the installed plugins and what is wrong with them."""
    done = _run(area.CHECK_PLUGINS, contracts.Nothing())
    _show(done, lambda: [click.echo(f"{'ok ' if c['ok'] else 'NOT'} {c['check']}: {c['detail']}")
                         for c in done["checks"]])


@plugin.command("new")
@click.argument("name")
@click.option("--publisher", default="", help="Your name, as the store will show it.")
def plugin_new(name, publisher) -> None:
    """Start a plugin of your own from the template, in a new folder NAME."""
    made = _run(area.NEW_PLUGIN, contracts.NewPlugin(name, publisher))
    _show(made, lambda: click.echo(f"Created {name}/. Next: cd {name} && pip install -e . && av plugin test ."))


@plugin.command("test")
@click.argument("folder", type=click.Path(exists=True, file_okay=False), default=".")
def plugin_test(folder) -> None:
    """Check the manifest of a plugin and run its conformance tests."""
    done = _run(area.TEST_PLUGIN, contracts.Folder(folder))
    _show(done, lambda: click.echo(f"{done['plugin']}: {done['tests']}"))


@plugin.command("docs")
@click.argument("folder", type=click.Path(exists=True, file_okay=False), default=".")
def plugin_docs(folder) -> None:
    """Write the plugin's README.md from its manifest."""
    made = _run(area.PLUGIN_DOCS, contracts.Folder(folder))
    _show(made, lambda: click.echo(f"Wrote {made['file']}"))
