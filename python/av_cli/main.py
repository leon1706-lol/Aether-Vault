import importlib
import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import click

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


def _deprecated_alias(command: click.Command, replacement: str) -> click.Command:
    import copy
    import functools

    alias = copy.copy(command)
    inner = command.callback

    @functools.wraps(inner)
    def wrapper(*args, **kwargs):
        from .core import current_output_mode

        if current_output_mode() != "json":
            click.echo(f"Deprecated: `av {command.name}` moves to `{replacement}` and is removed in v2.0.0.", err=True)
        return inner(*args, **kwargs)

    alias.callback = wrapper
    return alias


def _load_auth(group: click.Group) -> None:
    from .cmd_auth import auth, auth_add_user, auth_list_users, auth_remove_user

    group.add_command(auth)
    # Deprecated top-level aliases (removal: v2.0.0, development/deprecations.yml). Copies, so
    # the note shows only for the top-level spelling, never for `av auth add-user`.
    for original in (auth_add_user, auth_list_users, auth_remove_user):
        group.add_command(_deprecated_alias(original, f"av auth {original.name}"))


def _load_token(group: click.Group) -> None:
    from .cmd_token import token

    group.add_command(token)


def _load_tenant(group: click.Group) -> None:
    from .cmd_tenant import tenant

    group.add_command(tenant)


def _load_user(group: click.Group) -> None:
    from .cmd_user import user

    group.add_command(user)


def _load_role(group: click.Group) -> None:
    from .cmd_role import role

    group.add_command(role)


def _load_login(group: click.Group) -> None:
    from .cmd_login import login, logout, whoami

    for cmd in (login, logout, whoami):
        group.add_command(cmd)


def _load_idp(group: click.Group) -> None:
    from .cmd_idp import idp

    group.add_command(idp)


def _load_scim(group: click.Group) -> None:
    from .cmd_scim import scim

    group.add_command(scim)


def _load_admin(group: click.Group) -> None:
    from .cmd_admin import admin

    group.add_command(admin)


def _load_support(group: click.Group) -> None:
    from .cmd_support import support, support_bundle

    group.add_command(support_bundle)
    group.add_command(support)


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


def _load_context(group: click.Group) -> None:
    from .cmd_context import context

    group.add_command(context)


def _load_run(group: click.Group) -> None:
    from .cmd_run import run

    group.add_command(run)


def _load_env(group: click.Group) -> None:
    from .cmd_env import env
    from .cmd_env import replay as replay_cmd

    group.add_command(env)
    # Top-level alias so agents can `av replay <run|commit|snapshot-id>` directly
    # (v1.2.2); `av env replay` remains the canonical home.
    group.add_command(replay_cmd)


def _load_policy(group: click.Group) -> None:
    from .cmd_collab import company
    from .cmd_policy import policy as policy_group
    from .cmd_policy import promote

    policy_group.add_command(company)
    group.add_command(policy_group)
    group.add_command(promote)


def _load_watch(group: click.Group) -> None:
    from .cmd_watch import watch

    group.add_command(watch)


def _load_registry(group: click.Group) -> None:
    from .cmd_registry import registry
    from .cmd_registry import verify as registry_verify

    group.add_command(registry)
    # Top-level alias: docs have always told users to run `av verify <hash>`, so this
    # registers the same object under both names -- mirrors the `replay`/`env replay` pattern.
    group.add_command(registry_verify)


def _load_webhooks(group: click.Group) -> None:
    from .cmd_webhooks import webhooks

    group.add_command(webhooks)


def _load_audit(group: click.Group) -> None:
    from .cmd_audit import audit as audit_group

    group.add_command(audit_group)


def _load_improver(group: click.Group) -> None:
    from .cmd_improver import improver

    group.add_command(improver)


def _load_backend(group: click.Group) -> None:
    from .cmd_backend import backend

    group.add_command(backend)


def _load_freeze(group: click.Group) -> None:
    from .cmd_freeze import freeze, incident

    group.add_command(freeze)
    group.add_command(incident)


def _load_canary(group: click.Group) -> None:
    from .cmd_canary import canary

    group.add_command(canary)


def _load_eval(group: click.Group) -> None:
    from .cmd_eval import eval_group

    group.add_command(eval_group)


def _load_task(group: click.Group) -> None:
    from .cmd_task import task

    group.add_command(task)


def _load_plan(group: click.Group) -> None:
    from .cmd_plan import plan

    group.add_command(plan)


def _load_budget(group: click.Group) -> None:
    from .cmd_budget import budget

    group.add_command(budget)


def _load_scheduler(group: click.Group) -> None:
    from .cmd_scheduler import scheduler

    group.add_command(scheduler)


def _load_review(group: click.Group) -> None:
    from .cmd_review import critique, review

    group.add_command(review)
    group.add_command(critique)


def _load_lineage(group: click.Group) -> None:
    from .cmd_lineage import lineage, search

    group.add_command(lineage)
    group.add_command(search)


def _load_strategy(group: click.Group) -> None:
    from .cmd_strategy import strategy

    group.add_command(strategy)


def _load_lessons(group: click.Group) -> None:
    from .cmd_lessons import lessons

    group.add_command(lessons)


def _load_blackboard(group: click.Group) -> None:
    from .cmd_blackboard import blackboard

    group.add_command(blackboard)


def _load_sandbox(group: click.Group) -> None:
    from .cmd_sandbox import replay_actions, sandbox

    group.add_command(sandbox)
    group.add_command(replay_actions)


def _load_tools(group: click.Group) -> None:
    from .cmd_tools import tools

    group.add_command(tools)


def _load_daemon(group: click.Group) -> None:
    from .cmd_daemon import daemon

    group.add_command(daemon)


def _load_sci(group: click.Group) -> None:
    from .cmd_inspect import inspect_cmd
    from .cmd_units import units

    group.add_command(inspect_cmd)
    group.add_command(units)


def _load_workflow(group: click.Group) -> None:
    from .cmd_card import card
    from .cmd_compare import compare
    from .cmd_repro import repro
    from .cmd_sweep import sweep

    for command in (sweep, compare, card, repro):
        group.add_command(command)


def _load_docs(group: click.Group) -> None:
    from .cmd_docs import docs

    group.add_command(docs)


def _load_secrets(group: click.Group) -> None:
    from .cmd_secrets import secrets

    group.add_command(secrets)


def _load_domains(group: click.Group) -> None:
    from .cmd_aero import aero
    from .cmd_math import math
    from .cmd_physics import physics
    from .cmd_quant import quant

    group.add_command(quant)
    group.add_command(aero)
    group.add_command(physics)
    group.add_command(math)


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
    from . import cmd_migrate_run as moving
    from .cmd_certificate import certificate
    from .cmd_machine import hardware, migrate
    from .cmd_migrate_org import org, worker_command
    from .cmd_migrate_out import migrate_to

    migrate.add_command(org)
    migrate.add_command(certificate)
    migrate.add_command(migrate_to)
    migrate.add_command(worker_command)
    for command in (moving.guided, moving.from_source, moving.sources, moving.discover_local, moving.scan_computer, moving.suggest_setup, moving.inspect_source,
                    moving.plan_group, moving.run_plan, moving.resume, moving.status, moving.history, moving.pause, moving.sync, moving.cutover,
                    moving.cancel, moving.rollback, moving.report_command, moving.hydrate):
        migrate.add_command(command)
    group.add_command(migrate)
    group.add_command(hardware)


def _load_plugin(group: click.Group) -> None:
    from .cmd_plugin import plugin

    group.add_command(plugin)


def _load_bridge(group: click.Group) -> None:
    from .cmd_bridge import bridge

    group.add_command(bridge)


def _load_connection(group: click.Group) -> None:
    from .cmd_connection import connection

    group.add_command(connection)


def _load_accounts(group: click.Group) -> None:
    from .cmd_account import account
    from .cmd_billing import billing
    from .cmd_cloud import cloud
    from .cmd_device import device
    from .cmd_trial import trial

    for cmd in (account, billing, cloud, device, trial):
        group.add_command(cmd)


def _load_licenses(group: click.Group) -> None:
    from . import cmd_owner_price  # noqa: F401 -- adds `av owner price`
    from .cmd_license import license_
    from .cmd_owner import owner

    group.add_command(license_)
    group.add_command(owner)


def _load_hold(group: click.Group) -> None:
    from .cmd_hold import hold

    group.add_command(hold)


def _load_trash(group: click.Group) -> None:
    from .cmd_trash import project, trash

    group.add_command(project)
    group.add_command(trash)


def _load_collab(group: click.Group) -> None:
    from .cmd_collab import alerts, comment, page

    group.add_command(comment)
    group.add_command(alerts)
    group.add_command(page)


def _load_compliance(group: click.Group) -> None:
    from .cmd_compliance import compliance

    group.add_command(compliance)


def _load_ask(group: click.Group) -> None:
    from .cmd_ask import ask_command

    group.add_command(ask_command)


def _load_storage(group: click.Group) -> None:
    from .cmd_storage import storage

    group.add_command(storage)


def _load_stats(group: click.Group) -> None:
    from .cmd_stats import stats_command

    group.add_command(stats_command)


_LOADERS_BY_NAMES: list[tuple[tuple[str, ...], object]] = [
    (("stats",), _load_stats),
    (("storage",), _load_storage),
    (("ask",), _load_ask),
    (("compliance",), _load_compliance),
    (("comment", "alerts", "page"), _load_collab),
    (("project", "trash"), _load_trash),
    (("hold",), _load_hold),
    (("license", "owner"), _load_licenses),
    (("account", "billing", "cloud", "device", "trial"), _load_accounts),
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
    (("auth", "add-user", "list-users", "remove-user"), _load_auth),
    (("token",), _load_token),
    (("tenant",), _load_tenant),
    (("user",), _load_user),
    (("role",), _load_role),
    (("login", "logout", "whoami"), _load_login),
    (("idp",), _load_idp),
    (("scim",), _load_scim),
    (("admin",), _load_admin),
    (("support-bundle", "support"), _load_support),
    (("doctor", "gc"), _load_maintenance),
    (("test", "benchmark", "prove"), _load_devtools),
    (("graph", "handoff", "webui", "import-lightning", "import-transformers",
      "import-mlflow", "import-pytorch"), _load_integrations),
    (("diff",), _load_diff),
    (("context",), _load_context),
    (("run",), _load_run),
    (("env", "replay"), _load_env),
    (("policy", "promote"), _load_policy),
    (("watch",), _load_watch),
    (("registry", "verify"), _load_registry),
    (("webhooks",), _load_webhooks),
    (("audit",), _load_audit),
    (("improver",), _load_improver),
    (("freeze", "incident"), _load_freeze),
    (("canary",), _load_canary),
    (("eval",), _load_eval),
    (("task",), _load_task),
    (("plan",), _load_plan),
    (("budget",), _load_budget),
    (("scheduler",), _load_scheduler),
    (("review", "critique"), _load_review),
    (("lineage", "search"), _load_lineage),
    (("strategy",), _load_strategy),
    (("lessons",), _load_lessons),
    (("blackboard",), _load_blackboard),
    (("sandbox", "replay-actions"), _load_sandbox),
    (("tools",), _load_tools),
    (("daemon",), _load_daemon),
    (("migrate", "hardware"), _load_machine),
    (("connection",), _load_connection),
    (("plugin",), _load_plugin),
    (("bridge",), _load_bridge),
    (("inspect", "units"), _load_sci),
    (("sweep", "compare", "card", "repro"), _load_workflow),
    (("aero", "physics", "math", "quant"), _load_domains),
    (("docs",), _load_docs),
    (("secrets",), _load_secrets),
    (("backend",), _load_backend),
]

for _names, _loader in _LOADERS_BY_NAMES:
    for _name in _names:
        _AuthRetryGroup._LAZY_LOADERS[_name] = _loader
del _names, _loader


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
