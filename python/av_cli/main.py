import importlib
import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import click

from av_areas.registry import COMMANDS as AREA_COMMANDS

# V1.6.0 note: none of the stdlib imports above are called directly by this file's own
# ~500 lines anymore (the "Point-13 split" moved every command body into cmd_*.py) -- a
# same-session attempt to remove them as dead code broke `tests/test_cli.py`'s benchmark
# suite, which reaches `importlib.import_module` via `main_module.importlib` specifically
# because this module is the documented, stable "patch anchor" other test files already
# rely on for late-bound names (see cmd_auth.py/cmd_devtools.py/cmd_integrations.py/
# cmd_maintenance.py/cmd_repo.py's own "`_root.<name>`" convention) -- removing an import
# here isn't just a dead-code question, it can silently break a test's only handle on the
# real module object. Left in place deliberately; `concurrent.futures.ThreadPoolExecutor`
# was confirmed to have no such dependents (grepped, none found) and stays removed below.

if TYPE_CHECKING:
    from av_engine.client import VaultClient

_aether_core = None
_aether_core_load_attempted = False


def _get_aether_core():
    """Lazily import the aether_core pybind11 extension.

    Loading the compiled extension costs real time (~90ms) that no-op commands like a
    fully-cached `add` never recoup, since they never reach a hash/split call. Deferred to
    first actual use instead of importing unconditionally at module load.
    """
    global _aether_core, _aether_core_load_attempted
    if not _aether_core_load_attempted:
        try:
            import aether_core as _ac

            _aether_core = _ac
        except ImportError:
            _aether_core = None
        _aether_core_load_attempted = True
    return _aether_core


#: Stdlib modules callers reach as `main.<name>`: imported on first use, so no command pays for them at start-up.
_LAZY_STDLIB = frozenset({"datetime", "fnmatch", "hashlib", "json", "logging", "re", "shutil", "subprocess",
                          "tempfile", "uuid"})


def __getattr__(name: str):
    # PEP 562 module __getattr__: keeps `av_cli.main.VaultClient` resolvable (tests and
    # other callers monkeypatch it via this attribute) without paying for `import requests`
    # at module load time for commands that never touch the network — see local
    # `from .client import VaultClient` imports inside the command functions that need it.
    if name == "VaultClient":
        from av_engine.client import VaultClient

        return VaultClient
    # Same idea for cmd_devtools' two symbols (`test`/`benchmark`'s home module, otherwise
    # only imported on first `av test`/`av benchmark` invocation via _load_devtools above) --
    # a caller reading `main.BENCHMARK_NAMES`/`main._update_readme_test_badge` directly still
    # gets the real value, on demand, without forcing cmd_devtools eager for every command.
    if name in ("BENCHMARK_NAMES", "_update_readme_test_badge"):
        from . import cmd_devtools

        return getattr(cmd_devtools, name)
    if name in _LAZY_STDLIB:
        return importlib.import_module(name)
    raise AttributeError(name)


# --- Point-13 split: helpers live in core.py; commands live in cmd_*.py ---
# This module is the thin compat shell: it owns the cli group, the two
# monkeypatch-target functions below, registration ORDER (= av --help order),
# and the historical namespace surface tests/benchmarks import from here.


def _find_source_root() -> Path:
    """Locate the aether-vault source checkout this package was installed from.

    Only meaningful for an editable/dev install (`pip install -e .`); a wheel install has no
    `tests/` directory underneath it. Factored out as its own function (rather than inlined in
    `test_cmd`) so it can be monkeypatched independently in tests.
    """
    return Path(__file__).parents[2]


import json

from av_engine.repo import find_repo_root
from av_engine.threads import setup_logging

from .core import _AuthRetryGroup  # noqa: F401


@click.group(invoke_without_command=True, cls=_AuthRetryGroup)
@click.option("--verbose", is_flag=True, default=False, help="Enable debug logging.")
@click.option("--silent", is_flag=True, default=False, help="Suppress all output.")
@click.option(
    "--output",
    "output_mode",
    type=click.Choice(["text", "json"]),
    default="text",
    show_default=True,
    help="Agent-facing commands emit a stable JSON envelope instead of human text.",
)
@click.option(
    "--version",
    "show_version",
    is_flag=True,
    default=False,
    help="Print the installed version and exit (same source as the banner's corner).",
)
@click.pass_context
def cli(ctx: click.Context, verbose: bool, silent: bool, output_mode: str, show_version: bool) -> None:
    """Aether-Vault (AV Lite / AV Main): version control for ML models & datasets.

    `av edition` shows which edition is in effect."""
    ctx.ensure_object(dict)
    ctx.obj["output"] = output_mode
    from .core import set_output_mode

    set_output_mode(output_mode)
    setup_logging(verbose, silent)

    if show_version:
        from av_engine.fsutil import get_version

        click.echo(f"av {get_version()}")
        raise click.exceptions.Exit(0)

    if ctx.invoked_subcommand is not None:
        return

    # Bare `av` with no subcommand: in an already-initialized project, reconnect and drop
    # straight into the interactive session; otherwise fall back to the normal help screen.
    repo_root = find_repo_root()
    if repo_root is None:
        click.echo(ctx.get_help())
        click.echo("\nRun `av init` to get started.")
        return

    cfg = load_config(repo_root)
    from .cmd_repo import _reconnect_existing_repo

    _reconnect_existing_repo(repo_root, cfg)
    from . import repl

    repl.run_repl(repo_root, login_mode=cfg.get("login_mode", "local"))


# --- Command registration ---
#
# V1.5.0 perf work: every one of the ~45 command modules below used to be imported
# unconditionally right here, so even `av --version`/`--help` paid for every module's full
# dependency tree. Each module is now registered as one small loader against the exact
# command name(s) it produces; `_AuthRetryGroup.get_command` (core.py) imports+registers a
# module only the first time one of its names is actually resolved -- `av commit` now only
# ever imports `cmd_history`, never the other 44 modules. `--help`/completion need no import
# at all: `list_commands` is just this dict's keys, sorted (click.Group's own default
# `list_commands` is already alphabetical, so this preserves the exact prior `--help` order).
# `cli.add_command(...)` inside each loader is unchanged from the eager code it replaces --
# only WHEN it runs changed, never WHAT it registers.


def _load_repo(group: click.Group) -> None:
    from .cmd_repo import init, update

    group.add_command(init)
    group.add_command(update)


def _load_staging(group: click.Group) -> None:
    from .cmd_staging import add, config, file, rm, status, unstage

    for cmd in (config, add, file, rm, unstage, status):
        group.add_command(cmd)


def _load_history(group: click.Group) -> None:
    from .cmd_history import branch, checkout, commit, list_meta, log, push, restore, stash, switch

    for cmd in (commit, branch, checkout, switch, restore, log, stash, list_meta, push):
        group.add_command(cmd)


def _load_edition(group: click.Group) -> None:
    from .cmd_edition import edition

    group.add_command(edition)


def _load_capabilities(group: click.Group) -> None:
    from .cmd_capabilities import capabilities

    group.add_command(capabilities)


def _load_driver(group: click.Group) -> None:
    from .cmd_driver import driver

    group.add_command(driver)


def _load_quiet(group: click.Group) -> None:
    from .cmd_quiet import quiet

    group.add_command(quiet)


def _load_fs(group: click.Group) -> None:
    from .cmd_fs import fs

    group.add_command(fs)


def _load_upgrade(group: click.Group) -> None:
    from .cmd_upgrade import upgrade

    group.add_command(upgrade)


def _load_fsck(group: click.Group) -> None:
    from .cmd_fsck import fsck

    group.add_command(fsck)


def _load_sync(group: click.Group) -> None:
    from .cmd_sync import clone, fetch, merge, pull

    for cmd in (clone, pull, merge, fetch):
        group.add_command(cmd)


def _load_maintenance(group: click.Group) -> None:
    from .cmd_maintenance import doctor, gc

    group.add_command(doctor)
    group.add_command(gc)


def _load_devtools(group: click.Group) -> None:
    from .cmd_devtools import benchmark, prove_cmd, test_cmd

    group.add_command(test_cmd)
    group.add_command(benchmark)
    group.add_command(prove_cmd)


def _load_integrations(group: click.Group) -> None:
    from .cmd_integrations import (
        graph,
        handoff,
        import_lightning,
        import_mlflow,
        import_pytorch,
        import_transformers,
        webui_cmd,
    )

    for cmd in (graph, handoff, webui_cmd, import_lightning, import_transformers,
                import_mlflow, import_pytorch):
        group.add_command(cmd)


def _load_diff(group: click.Group) -> None:
    from .cmd_diff import diff

    group.add_command(diff)


def _load_watch(group: click.Group) -> None:
    from .cmd_watch import watch

    group.add_command(watch)


def _load_backend(group: click.Group) -> None:
    from .cmd_backend import backend

    group.add_command(backend)


def _load_daemon(group: click.Group) -> None:
    from .cmd_daemon import daemon

    group.add_command(daemon)


def _load_docs(group: click.Group) -> None:
    from .cmd_docs import docs

    group.add_command(docs)


def _load_rev(group: click.Group) -> None:
    from . import cmd_rev

    for command in (cmd_rev.show, cmd_rev.revert, cmd_rev.reset, cmd_rev.reflog, cmd_rev.ls_files, cmd_rev.ls_tree):
        group.add_command(command)


def _load_shell(group: click.Group) -> None:
    from .cmd_shell import completion, help_cmd

    group.add_command(completion)
    group.add_command(help_cmd)


def _load_tag(group: click.Group) -> None:
    from .cmd_tag import tag

    group.add_command(tag)


def _load_remote(group: click.Group) -> None:
    from .cmd_remote import remote

    group.add_command(remote)


def _load_machine(group: click.Group) -> None:
    from .cmd_machine import hardware

    group.add_command(hardware)


def _load_device(group: click.Group) -> None:
    from .cmd_device import device

    group.add_command(device)


def _load_collab(group: click.Group) -> None:
    from .cmd_collab import alerts, comment, page

    group.add_command(comment)
    group.add_command(alerts)
    group.add_command(page)


def _load_ask(group: click.Group) -> None:
    from .cmd_ask import ask_command

    group.add_command(ask_command)


def _load_storage(group: click.Group) -> None:
    from .cmd_storage import storage

    group.add_command(storage)


_LOADERS_BY_NAMES: list[tuple[tuple[str, ...], object]] = [
    (("storage",), _load_storage),
    (("ask",), _load_ask),
    (("comment", "alerts", "page"), _load_collab),
    (("device",), _load_device),
    (("init", "update"), _load_repo),
    (("config", "add", "file", "rm", "unstage", "status"), _load_staging),
    (("commit", "branch", "checkout", "switch", "restore", "log", "stash", "list-meta", "push"), _load_history),
    (("edition",), _load_edition),
    (("capabilities",), _load_capabilities),
    (("driver",), _load_driver),
    (("fs",), _load_fs),
    (("quiet",), _load_quiet),
    (("upgrade",), _load_upgrade),
    (("fsck",), _load_fsck),
    (("clone", "pull", "merge", "fetch"), _load_sync),
    (("show", "revert", "reset", "reflog", "ls-files", "ls-tree"), _load_rev),
    (("completion", "help"), _load_shell),
    (("tag",), _load_tag),
    (("remote",), _load_remote),
    (("doctor", "gc"), _load_maintenance),
    (("test", "benchmark", "prove"), _load_devtools),
    (("graph", "handoff", "webui", "import-lightning", "import-transformers",
      "import-mlflow", "import-pytorch"), _load_integrations),
    (("diff",), _load_diff),
    (("watch",), _load_watch),
    (("daemon",), _load_daemon),
    (("hardware",), _load_machine),
    (("docs",), _load_docs),
    (("backend",), _load_backend),
]

for _names, _loader in _LOADERS_BY_NAMES:
    for _name in _names:
        _AuthRetryGroup._LAZY_LOADERS[_name] = _loader
del _names, _loader


def _area_loader(module: str, attr: str):
    def load(group: click.Group) -> None:
        group.add_command(getattr(importlib.import_module(module), attr))

    return load


for _name, (_module, _attr, _edition) in AREA_COMMANDS.items():  # the commands the areas declare
    _AuthRetryGroup._LAZY_LOADERS[_name] = _area_loader(_module, _attr)
del _name, _module, _attr, _edition


# Historical namespace surface (tests/benchmarks import these from here):
from .core import (  # noqa: F401,E402
    flush_pending_push,
    iter_working_files,
    load_config,
    load_registry,
    queue_pending_push,
    save_config,
    update_registry,
    upload_commit_objects,
)


def run() -> None:
    """Console-script entry point. Wraps `cli()` so the opt-in auto-update check runs
    exactly once per OS process on exit -- including after any REPL session, which calls
    `cli.main()` once per line typed, not once per process. Any failure in the update
    check itself is swallowed so it can never mask the real command's exit code."""
    try:
        cli(prog_name="av")  # fixed: completion's env var is derived from it (av.exe would break it)
    finally:
        # V1.6.0 (WS2.1): a cheap raw read of the user config -- not a real `import
        # update_check` -- decides whether there's anything to do at all. `update_check`'s
        # own module scope imports `packaging`, and an opted-in `maybe_auto_update()` goes
        # on to import `requests` (-> `urllib3`/`urllib.parse`) every single time: real cost
        # this `finally` block used to pay on EVERY command, even a no-op `status`/`add`,
        # regardless of whether the user ever opted in (the overwhelming common case is
        # they haven't -- `auto_update` defaults False and nothing here sets it without an
        # explicit `av update --enable-auto-update`).
        from av_engine.fsutil import USER_CONFIG_DIR

        try:
            cfg_text = (USER_CONFIG_DIR / "config.json").read_text(encoding="utf-8")
            auto_update_on = json.loads(cfg_text).get("auto_update", False)
        except (OSError, ValueError):
            auto_update_on = False

        if auto_update_on:
            from . import update_check

            try:
                update_check.start_background_update()
            except Exception:
                pass


if __name__ == "__main__":
    run()
