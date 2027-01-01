"""Shared multi-consumer helpers for the av_cli command modules.

Extracted from main.py verbatim (Point-13 split): every helper here is used by more than
one command module. Command implementations live in `cmd_*.py`; `main.py` is the thin
compat shell (cli group construction, registration order, patch-target owners, re-exports).

Import-hub note: this module intentionally re-exports the stdlib/third-party names the
command bodies rely on (json/os/click/Path/Index/...), because cmd modules start with
`from .core import *` — keeps per-module headers tiny without eager heavy imports.

V1.6.0 (WS2.1): `datetime`, `shutil`, `subprocess`, `tempfile`, `uuid`, and
`urllib.parse`/`concurrent.futures.ThreadPoolExecutor` are deliberately NOT imported here
at module scope anymore, even though several functions below still use them -- every one
of those uses sits behind a code path `status`/a no-op `add` never reaches (a real commit,
a real upload, a restore, a one-time config backfill, `av init`, ...), so each has its own
local `import` right at first use instead. This module is loaded by EVERY command via
`from .core import *`, so a module-level import here is a cost every single invocation
pays regardless of which command actually runs -- unlike a local import, which only costs
the invocations that reach that line. `tempfile` and `urllib.parse` in particular had ZERO
internal use in this file even before this change; they existed purely to re-export to
`cmd_devtools.py`/`cmd_integrations.py`, which now import them directly instead.

Stated plainly rather than overclaimed: for a real end-to-end `av status`/`av add`
invocation through the actual CLI, `main.py` itself still imports `datetime`, `shutil`,
`subprocess`, `tempfile`, and `uuid` at ITS OWN module scope regardless of anything this
file does (see its own top-of-file comment -- a same-session attempt to remove those broke
`test_cli.py`'s patch-anchor dependencies on `main_module.subprocess`/`main_module.shutil`
specifically, a real, already-diagnosed constraint, not an oversight). So the practical,
verified win for the full CLI path today is `urllib.parse` and
`concurrent.futures.ThreadPoolExecutor` only (`tests/test_import_graph.py`'s
`test_status_in_a_real_repo_does_not_load_heavy_stdlib_modules` /
`test_noop_add_does_not_load_heavy_stdlib_modules` assert exactly that, honestly, not the
full list). The rest of this trim is still worth doing regardless: it's correct either way,
it's what makes the two names above actually reach zero, and it fully benefits any caller
of these functions that doesn't route through `main.py`'s CLI group at all (e.g. a daemon
process past its own one-time `main.py` import, or a script importing `av_cli.core`
directly) — the cost just isn't paid twice by every request once it's the daemon that's
warm rather than a fresh process. See `src/launcher/README.md`/`architecture.md`'s Daemon
Contract section for that path.
"""

from __future__ import annotations

import contextlib
import copy
import functools
import hashlib
import fnmatch
import json
import os
import re as _re
import sys
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Callable

import click

from av_core.errors import AVError

from av_engine import transport
from av_engine import repoformat
from av_engine import journal
from av_engine import editions

from av_engine.threads import (  # noqa: F401
    _log_level,
    _av_logger,
    _LazyLogger,
    logger,
    _get_aether_core,
    cpu_count_for_threading,
    resolve_threads,
    python_pool_size,
    _env_int,
    _DEFAULT_STAGE_RESERVE_MB,
    stage_worker_budget_mb,
    effective_stage_workers,
    _NATIVE_THREADS_CEILING,
    native_threads_cap,
    configure_native_threads,
    release_native_pool,
    setup_logging,
    _stage_buffer_cap_bytes,
)
from av_engine.ignore import (  # noqa: F401
    _IGNORED_DIRS,
    _DEFAULT_IGNORED_DIR_NAMES,
    _normcase,
    _default_ignores_enabled,
    read_ignore_lines,
    _strip_ignore_trailing_spaces,
    _compiled_glob,
    _fn_match,
    load_avignore_patterns,
    _matches_avignore,
    _GitignoreRule,
    _glob_segments_match,
    _parse_gitignore_lines,
    load_gitignore_rules,
    _gitignore_rule_matches,
    _is_gitignored,
    iter_working_files,
    _walk_working,
    visible_working_file,
)
from av_engine.repo import (  # noqa: F401
    find_repo_root,
    configured_remote,
    require_remote,
    _config_cache,
    _opted_in,
    load_config,
    save_config,
    commit_author,
    load_registry,
    update_registry,
    _init_repo_structure,
    ORIGIN,
    resolve_remote,
)
from av_engine.contracts import (  # noqa: F401
    _CONTRACT_SCHEMA_NAMES,
    load_contract_schema,
)
from av_engine.pending import (  # noqa: F401
    load_pending_push,
    save_pending_push,
    _entry_remote,
    queue_pending_push,
    queue_pending_pushes,
    remove_pending_push,
    upload_commit_objects,
    _ref_contains,
    flush_pending_push,
)
from av_engine.envsnapshot import (  # noqa: F401
    ENV_SNAPSHOT_RELPATH,
    env_snapshot_file,
    canonical_env_bytes,
    env_snapshot_id,
    load_env_snapshot,
)
from av_engine.staging import (  # noqa: F401
    _fused_staging_enabled,
    hash_file_safe,
    _INLINE_PUBLISH_MAX_BYTES,
    CHUNKABLE_EXTS,
    _publish_inline,
    hash_and_publish_whole_file,
    get_file_meta_safe,
    compare_meta_safe,
    _Touched,
    _compute_stage_result,
    _Done,
    _start_blocklist,
    _start_layer_blocklists,
    _publish_blocklist,
    _attach_blocklists,
    apply_stage_result,
    stage_one_file,
)
from av_engine.status import (  # noqa: F401
    compute_status,
    _status_full,
)
from av_engine.objects import (  # noqa: F401
    materialize_file,
    _stream_piece,
    _copy_verified,
    read_committed_to_temp,
    _object_digest,
    tree_missing_objects,
    remove_file_and_pointer,
    _replace_or_accept_concurrent_publish,
    _atomic_publish_object,
    _assemble_natively,
)
from av_engine.commitpath import (  # noqa: F401
    _persist_natively,
    _finalize_commit,
    commit_staged,
    _commit_staged_locked,
    BranchMovedError,
    NothingChangedError,
    parse_metric_args,
    capture_code_pointer,
    resolve_run_id,
    tip_run_id,
)
from av_engine.treecommit import (  # noqa: F401
    _MemoryIndex,
    commit_tree_changes,
    commit_scoped_paths,
)
from av_engine.materialize import (  # noqa: F401
    resolve_rev,
    resolve_head_tree,
    _collect_dirty_paths,
    _clear_the_way,
    merge_blockers,
    _materialize_tree,
)
from av_engine.importhistory import (  # noqa: F401
    Content,
    ImportedCommit,
    IMPORT_BATCH,
    import_history,
    imported_commits,
    _piece_hashes,
    _read_piece,
    _write_imported,
    _flush_imported,
    _restore_imported,
    _settle_imported,
)
from av_core.outputmode import current_output_mode, set_output_mode  # noqa: F401

if TYPE_CHECKING:
    from av_engine.client import VaultClient

from .exceptions import (
    AmbiguousCommitHash,
    AetherVaultException,
    AuthenticationError,
    NetworkError,
    RemoteError,
    StorageError,
    ValidationError,
)
from .fsutil import (
    RepoLock,
    atomic_write_json,
    applying,
    replaying,
    atomic_write_json_compact,
    atomic_write_text,
    make_private,
    find_commit_file,
    read_text_with_retry,
)
from av_engine.index import Index
from .pointer import (
    create_pointer,
    get_pointer_path,
    is_pointer_file,
    parse_pointer,
)


# UnicodeEncodeError before the command logic even runs.
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

from av_engine import stage_math
from . import __version__
from .exceptions import (
    AetherVaultException,
    AmbiguousCommitHash,
    BadMetricError,
    CorruptStateError,
    IntegrityFailedError,
    MissingObjectError,
    PathInTheWayError,
    NetworkError,
    NoRemoteError,
    ReportedValidationError,
    StorageError,
    UnsafePathError,
    ValidationError,
)
from av_engine.index import Index
from av_engine.pathsafe import ensure_parent_dirs, safe_repo_path, validate_tree_paths
from av_engine.pointer import create_pointer, get_pointer_path, is_pointer_file, parse_pointer

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# V1.5.0: deterministic multithreading -- `--threads`/`AV_THREADS`/`.av/config "threads"`
# resolve to one thread count, shared by the Python-side worker pool (parallel `add`, see
# cmd_staging.py) and the C++ core's own shared pool (aether_core.set_max_threads) so both
# layers agree instead of the Python pool's N workers each spawning their own C++ pool.
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Repo helpers
# ---------------------------------------------------------------------------


def ensure_repo() -> Path:
    repo_root = find_repo_root()
    if not repo_root:
        # v1.2.5: routed through fail() so this honors the documented exit-code registry
        # (exit 10, not ClickException's default 1) and gets a proper JSON envelope under
        # --output json instead of styled text. get_current_context(silent=True) is safe
        # here — every real caller runs inside a live click command invocation.
        fail(click.get_current_context(silent=True), "not_a_repo",
             "Not an Aether-Vault repository (or any of the parent directories). Create one with `av init`.")
    check_format(repo_root)
    journal.recover_on_open(repo_root)  # re-applies commits a crash left only in the journal
    return repo_root


def check_format(repo_root: Path, command: str | None = None) -> None:
    """Refuses to write to a repository made by a newer av; read-only commands warn and continue."""
    problem = repoformat.problem(load_config(repo_root))
    if problem is None:
        return
    ctx = click.get_current_context(silent=True)
    if command is None and ctx is not None:
        command = ctx.find_root().invoked_subcommand
    if command in repoformat.READ_ONLY_COMMANDS:
        click.echo(f"Warning: {problem} Reading still works.", err=True)
        return
    fail(ctx, "format_unsupported", problem)


def _is_network_error(exc: BaseException) -> bool:
    """A connection failure that escaped a command: never a traceback, always the documented
    `unreachable_queued` envelope. `requests` is only consulted when something already imported it."""
    if isinstance(exc, (ConnectionError, TimeoutError)):
        return True
    requests_mod = sys.modules.get("requests")
    return requests_mod is not None and isinstance(exc, requests_mod.exceptions.RequestException)


def _main_only_command(path: str) -> click.Command:
    """Stands in for a command AV Lite does not have: any arguments, one answer (exit 27)."""
    def refuse(**_kwargs) -> None:
        fail(None, "edition_required", editions.requirement_message(), command=path)

    return click.Command(path.split()[-1], callback=refuse, add_help_option=False, help="Needs AV Main. What it does: https://leon1706-lol.github.io/Aether-Vault/docs/reference/editions/",
                         params=[click.Argument(["args"], nargs=-1, type=click.UNPROCESSED)],
                         context_settings={"ignore_unknown_options": True, "allow_extra_args": True})


class EditionGroup(click.Group):
    """A Lite command group with some Main-only subcommands: in Lite those are hidden and answer `edition_required`."""

    def __init__(self, *args, edition_key: str | None = None, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.edition_key = edition_key or self.name  # "driver workload" for a nested group

    def list_commands(self, ctx: click.Context) -> list[str]:
        return [n for n in super().list_commands(ctx) if not (editions.is_lite() and n in editions.MAIN_SUBCOMMANDS[self.edition_key])]

    def get_command(self, ctx: click.Context, name: str):
        cmd = super().get_command(ctx, name)
        if cmd is not None and name in editions.MAIN_SUBCOMMANDS[self.edition_key] and editions.is_lite():
            return _main_only_command(f"{self.edition_key} {name}")
        return cmd


def require_main(what: str, command: str, instead: str = "") -> None:
    """For a Lite command's Main-only option. `instead` names what Lite does have."""
    if editions.is_lite():
        hint = f"\n\n{instead}" if instead else ""
        fail(None, "edition_required", editions.requirement_message(what) + hint, command=command)


class _AuthRetryGroup(click.Group):
    """`cli`'s class — catches AuthenticationError from *any* subcommand in one place
    rather than wrapping each server-talking command individually. Re-runs the command
    from scratch after saving a token rather than silently retrying mid-operation, since
    resuming a partially-completed multi-step operation with a freshly swapped credential
    is riskier than asking the user to re-invoke it.

    Also carries V1.5.0's lazy command registration: `main.py` used to `from .cmd_X import
    ...` all ~45 command modules unconditionally at import time, which is most of why every
    `av` invocation (including a plain `--version`/`--help`) paid for every command module's
    entire dependency tree. `main.py` now registers one small loader function per module
    against the command name(s) it produces (`_LAZY_LOADERS`) instead of importing eagerly;
    `get_command` imports+registers a module's commands only the first time one of its names
    is actually resolved. `list_commands` (used for `--help`/completion) needs no import at
    all -- the loader dict's keys ARE the command names, known upfront without running any
    loader.
    """

    _LAZY_LOADERS: dict = {}

    def list_commands(self, ctx: click.Context | None) -> list[str]:
        names = sorted(set(self.commands) | set(self._LAZY_LOADERS))
        if editions.is_lite():
            return [n for n in names if editions.is_lite_command(n)]
        return names

    def format_commands(self, ctx: click.Context, formatter: click.HelpFormatter) -> None:
        super().format_commands(ctx, formatter)
        hidden = len(set(self.commands) | set(self._LAZY_LOADERS)) - len(self.list_commands(ctx))
        if hidden:
            formatter.write_paragraph()
            formatter.write_text(f"{hidden} more commands in AV Main: av capabilities")

    def get_command(self, ctx: click.Context | None, name: str):
        if name in self._LAZY_LOADERS and name not in editions.LITE_COMMANDS and editions.is_lite():
            return _main_only_command(name)
        cmd = self.commands.get(name)
        if cmd is not None:
            return cmd
        loader = self._LAZY_LOADERS.get(name)
        if loader is None:
            return None
        loader(self)  # calls self.add_command(...) for every name this module produces
        return self.commands.get(name)

    def invoke(self, ctx: click.Context):
        code, tokens = 0, list(ctx.args)  # click empties ctx.args while dispatching
        try:
            return self._invoke_guarded(ctx)
        except SystemExit as exc:
            code = exc.code if isinstance(exc.code, int) else 1
            raise
        except (click.exceptions.Exit, click.ClickException) as exc:
            code = exc.exit_code
            raise
        except BaseException:
            code = 1
            raise
        finally:
            if ctx.parent is None:
                self._record_agent_action(ctx, code, tokens)

    def _record_agent_action(self, ctx: click.Context, code: int, tokens: list[str]) -> None:
        """Appends the invoked command to `.av/actions.jsonl` when it is an agent decision (`actionlog.is_mutating`)."""
        first = ctx.invoked_subcommand
        if not first or first.startswith("-"):
            return
        from av_engine import actionlog

        words, rest, cmd = [first], tokens, self.get_command(ctx, first)
        while isinstance(cmd, click.Group):
            token = next((a for a in rest if not a.startswith("-")), None)
            nxt = cmd.get_command(ctx, token) if token else None
            if nxt is None:
                break
            words.append(token)
            rest.remove(token)
            cmd = nxt
        if actionlog.is_mutating(words) and "--help" not in rest:
            actionlog.record(find_repo_root(), words, "cli", code, rest)

    def _invoke_guarded(self, ctx: click.Context):
        # V1.5.0 perf fix: both imports below used to sit at the top of this method,
        # unconditionally, on EVERY single command dispatch (this override wraps the whole
        # group, so it ran even for `av --version`/`--help`) — `ui`'s module-level
        # `questionary`/`rich` imports alone measured ~1.3-1.4s, silently defeating the P2
        # lazy-command-registration work for literally every invocation. Deferred to inside
        # the except block, which only runs on an actual 401 (rare, interactive-auth path).
        #
        # `except Exception` here (needed to catch *anything*, not just AuthenticationError,
        # without importing `.client` up front) also catches `click.exceptions.Exit` -- which
        # `--version`'s own handler raises on every single call -- so a plain
        # `from .client import AuthenticationError` + isinstance check right here would
        # import `.client` (and its `requests` dependency) on literally every invocation,
        # reintroducing the exact cost this fix removes. Instead: peek at `sys.modules`
        # first. Whatever raised a real AuthenticationError must have already imported
        # `.client` to construct one, so "not imported yet" cheaply proves "not this
        # exception" without ever triggering the import ourselves.
        try:
            return super().invoke(ctx)
        except IntegrityFailedError as exc:
            fail(ctx, "integrity_failed", exc.message)
        except AVError as exc:
            fail(ctx, exc.code, exc.message, data=exc.data or None)
        except ReportedValidationError as exc:
            extra = {"candidates": exc.candidates} if getattr(exc, "candidates", None) else {}
            fail(ctx, "validation", exc.message, data={"reason": exc.reason, **extra})
        except Exception as exc:
            if _is_network_error(exc):
                fail(ctx, "unreachable_queued", f"Registry unreachable: {exc}")
            refused = getattr(exc, "av_code", None)
            if refused:
                fail(ctx, refused, str(exc))
            client_mod = sys.modules.get(f"{__name__.rsplit('.', 1)[0]}.client")
            auth_error_cls = getattr(client_mod, "AuthenticationError", None) if client_mod else None
            if auth_error_cls is None or not isinstance(exc, auth_error_cls):
                raise
            from . import ui

            # v1.2.5: exit 12 (auth_failed) via fail() in all three outcomes below, not a
            # bare sys.exit(1) — honors the documented exit-code registry and, in the
            # non-interactive case, emits a proper JSON envelope under --output json.
            if not ui.is_interactive() or output_is_json(ctx):
                fail(ctx, "auth_failed",
                     "This registry is protected and needs a valid access token. Set "
                     "one with `av auth set-token <token>` (ask whoever manages this registry "
                     "for the current one), then retry.")

            click.secho("This registry is protected — enter the access token to continue.", fg="yellow")
            import questionary

            token = questionary.password("Access token:").ask()
            if not token:
                fail(ctx, "auth_failed", "No token entered — aborting.")

            repo_root = find_repo_root()
            if repo_root is not None:
                cfg = load_config(repo_root)
                cfg["remote_api_token"] = token
                save_config(repo_root, cfg)
                click.secho("Token saved. Please re-run the command.", fg="green")
            else:
                click.secho(
                    "Token entered, but no .av repository found here to save it in — "
                    "re-run `av auth set-token` from inside the repo.",
                    fg="yellow",
                )
            # The info line above already told the human what happened; exit 12 (not 0)
            # because THIS invocation still did nothing — the caller must re-run it.
            sys.exit(EXIT_AUTH_FAILED)


# ---------------------------------------------------------------------------
# Pending-push queue: commits made while the remote server was unreachable
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Env snapshot identity (v1.2.2 env snapshot/replay)
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Agent surface: structured output envelope + stable exit-code contract (v1.2.0)
# ---------------------------------------------------------------------------
# Commands reachable by agents emit either human text or a single JSON envelope,
# selected by the root group's --output flag. The envelope shape is a compatibility
# surface: {"ok": bool, "data": ..., "error": {"code","message"}|null, "meta": {...}}.
# See docs/agents/for-agents.md; the exit-code table below is part of that contract.

from av_core.errors import (  # noqa: E402 - the contract's table, kept in the base layer
    EXIT_OK, EXIT_USAGE, EXIT_NOT_A_REPO, EXIT_NOTHING_TO_COMMIT, EXIT_AUTH_FAILED, EXIT_UNREACHABLE_QUEUED,
    EXIT_CONFLICT, EXIT_VALIDATION, EXIT_POLICY_DENIED, EXIT_BUDGET_EXHAUSTED, EXIT_FROZEN, EXIT_REVIEW_REQUIRED,
    EXIT_SCOPE_DENIED, EXIT_LOGIN_REQUIRED, EXIT_TENANT_DENIED, EXIT_PLAN_REQUIRED, EXIT_ACCOUNT_LOCKED,
    EXIT_FORMAT_UNSUPPORTED, EXIT_INTEGRITY_FAILED, EXIT_EDITION_REQUIRED, EXIT_DRIVER_REQUIRED, EXIT_MOUNT_FAILED,
    EXIT_MIGRATION_INCOMPLETE, EXIT_PLUGIN_REFUSED,
)
from av_core.errors import EXIT_CODES as _EXIT_CODES  # noqa: E402


def output_is_json(ctx) -> bool:
    """True when the root group was invoked with --output json."""
    return bool(ctx and isinstance(ctx.obj, dict) and ctx.obj.get("output") == "json")


def json_envelope(command: str, data=None, error_code: str | None = None,
                  error_message: str | None = None, error_data: dict | None = None) -> dict:
    """Builds the one-and-only agent-facing response shape. `error_data` is an optional
    dict of machine-readable failure context (conflict file lists, racing run/commit ids,
    remediation lines), omitted entirely when empty so old clients see no shape change."""
    from . import _version

    try:
        version = _version.__version__
    except Exception:
        version = "dev"
    env: dict = {
        "ok": error_code is None,
        "data": data if data is not None else {},
        "error": None,
        "meta": {"command": command, "version": version},
    }
    if error_code is not None:
        env["error"] = {"code": error_code, "message": error_message or ""}
        if error_data:
            env["error"]["data"] = error_data
    return env


def emit_json(ctx, command: str, data=None) -> None:
    """Prints an ok-envelope for `command` (call instead of human output in JSON mode)."""
    click.echo(json.dumps(json_envelope(command, data=data)))


def fail(ctx, code: str, message: str, command: str | None = None, data: dict | None = None,
         quiet_text: bool = False):
    """Uniform failure path: JSON envelope + documented exit code in one raise. Always
    raises -- call sites stop here. `quiet_text=True` skips the generic "Error: {message}"
    line in text mode, for call sites that already printed a richer explanation."""
    if ctx is None:
        # Most call sites pass ctx=None (no live context handy at that point in the call
        # chain). click.get_current_context(silent=True) finds the REAL context of
        # whichever command is running, so this still correctly honors JSON mode.
        ctx = click.get_current_context(silent=True)
    exit_code = _EXIT_CODES.get(code, EXIT_VALIDATION)
    cmd = command or (ctx.command.name if ctx and getattr(ctx, "command", None) else "av")
    if output_is_json(ctx):
        click.echo(json.dumps(json_envelope(cmd, error_code=code, error_message=message,
                                             error_data=data)))
    elif not quiet_text:
        click.secho(f"Error: {message}", fg="red", err=True)
    # Always SystemExit, never ctx.exit(): Context.exit() raises click.exceptions.Exit,
    # which CliRunner.invoke(standalone_mode=False) silently swallows, leaving
    # result.exit_code at 0 regardless of the code passed. A bare SystemExit propagates
    # correctly either way, so it's the only mechanism used here.
    raise SystemExit(exit_code)


def compression_option(func):
    """`--compress/--no-compress` for one command: sets `AV_COMPRESS` while it runs, so every object it writes,
    downloads or uploads follows the flag (also inside the daemon, where the previous value must come back)."""
    @functools.wraps(func)
    def wrapper(*args, compress: bool | None = None, **kwargs):
        if compress is None:
            return func(*args, **kwargs)
        previous = os.environ.get("AV_COMPRESS")
        os.environ["AV_COMPRESS"] = "1" if compress else "0"
        try:
            return func(*args, **kwargs)
        finally:
            if previous is None:
                os.environ.pop("AV_COMPRESS", None)
            else:
                os.environ["AV_COMPRESS"] = previous

    return click.option("--compress/--no-compress", "compress", default=None,
                        help="Compress large objects this command stores or sends "
                             "(default: AV_COMPRESS, then `av config --compression`, then off).")(wrapper)
