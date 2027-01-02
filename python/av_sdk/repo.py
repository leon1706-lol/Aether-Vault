"""av_sdk.Repo: a repository for programs.

Every method is declared by an area (`av_areas/<area>/sdk`) and runs the operation the command of the same name runs,
without the click app: no chdir, no stdout capture, no output parsing. Return values mirror the CLI's `--output json`
data payloads so agents can switch between the two surfaces freely.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, NoReturn
import functools
import importlib
from pathlib import Path

from av_areas.registry import SDK_METHODS
from av_core.errors import AVError
from av_engine.exceptions import AetherVaultException

from .exceptions import SDKError, error_from_code


# A type checker cannot follow methods that are put on the class at run time.
if TYPE_CHECKING:
    class _AreaMethods:
        """Whatever the areas declare."""

        def __getattr__(self, name: str) -> Any: ...
else:
    _AreaMethods = object


class Repo(_AreaMethods):
    """Agent-facing handle for one Aether-Vault repository."""

    def __init__(self, path: str | Path):
        self.path = Path(path).resolve()
        if not (self.path / ".av").is_dir():
            raise error_from_code("not_a_repo",
                                  f"{self.path} is not an Aether-Vault repository (no .av/).")
        self._recover()

    @classmethod
    def init(cls, path: str | Path, *, compress: bool | None = None) -> "Repo":
        """Creates a repository at `path` (and the directory if needed) and opens it. No network, no services."""
        from av_areas.vault import area, contracts
        from av_core import operations
        from av_engine import editions

        root = Path(path).resolve()
        if (root / ".av").is_dir():
            raise error_from_code("validation", f"{root} is already an Aether-Vault repository.")
        root.mkdir(parents=True, exist_ok=True)
        operations.run(area.INIT, contracts.InitRepository(root, "local", compress),
                       operations.Context(caller="sdk", edition=editions.current()))
        return cls(root)

    def _recover(self) -> None:
        from av_engine import journal

        journal.recover_on_open(self.path)

    def __enter__(self) -> "Repo":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        return None

    # -- internal helpers -----------------------------------------------------

    def _cfg(self) -> dict:
        from av_engine.repo import load_config

        return load_config(self.path)

    def _client(self, remote: str | None = None):
        from av_engine.client import shared_client
        from av_engine.repo import resolve_remote

        return shared_client(*resolve_remote(self.path, self._cfg(), remote=remote))

    def _run_id(self) -> str | None:
        from av_engine.commitpath import resolve_run_id

        return resolve_run_id(self.path)

    def _operate(self, operation, request, **hooks):
        """Runs an area's operation for this repository; a refusal is its typed SDK error. `hooks` are what the
        service takes from its caller instead of making its own."""
        from av_core import operations
        from av_engine import editions

        context = operations.Context(caller="sdk", root=self.path, edition=editions.current(),
                                     check_writable=self._writable, extra=hooks)

        def run():
            try:
                return operations.run(operation, request, context)
            except AVError as refusal:
                raise error_from_code(refusal.code, refusal.message) from None

        return self._restoring(run)

    @staticmethod
    def _refused(exc: Exception) -> None:
        """A registry that refuses (sign-in, plan, lock, policy) reaches callers as its typed SDK error."""
        from av_engine.refusals import AuthenticationError

        code = getattr(exc, "av_code", None) or ("auth_failed" if isinstance(exc, AuthenticationError) else None)
        if code:
            raise error_from_code(code, str(exc)) from None

    @staticmethod
    def _fail(code: str, message: str) -> NoReturn:
        raise error_from_code(code, message)

    @staticmethod
    def _wrap_validation(fn):
        try:
            return fn()
        except SDKError:
            raise
        except AetherVaultException as exc:
            raise SDKError("validation", str(exc)) from None

    def _in_repo(self, path: str | Path) -> Path:
        """Relative paths resolve against the repository, not the caller's working directory."""
        return Path(path) if Path(path).is_absolute() else self.path / path

    def _writable(self) -> None:
        from av_engine import repoformat

        problem = repoformat.problem(self._cfg())
        if problem:
            raise error_from_code("format_unsupported", problem)

    def _restoring(self, fn):
        """`fn()`, with what the engine raises turned into the SDK's typed errors."""
        import click
        from av_engine.exceptions import IntegrityFailedError, MissingObjectError, NetworkError

        try:
            return fn()
        except SDKError:
            raise
        except (MissingObjectError, IntegrityFailedError) as exc:
            raise error_from_code("integrity_failed", exc.message) from None
        except NetworkError as exc:
            raise error_from_code("unreachable_queued", exc.message) from None
        except click.ClickException as exc:
            raise error_from_code("validation", exc.message) from None
        except Exception as exc:
            self._refused(exc)
            raise


def _recorded(method, words: list[str]):
    """Wraps an SDK method so it appends to the agent action log, like the CLI's same-named command."""
    import functools

    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        from av_engine import actionlog

        code = 0
        try:
            return method(self, *args, **kwargs)
        except SDKError as exc:
            code = exc.exit_code
            raise
        except BaseException:
            code = 1
            raise
        finally:
            actionlog.record(self.path, words, "sdk", code)

    return wrapper


def _recording(name: str, method):
    """`method`, appending to the action log if its name is that of a mutating command (`improver_register`,
    `budget_set`, ...). The words come from the method name; SDK's singular `tool_` is the CLI group `tools`."""
    from av_engine.actionlog import is_mutating

    words = name.split("_")
    words[0] = {"tool": "tools"}.get(words[0], words[0])
    return _recorded(method, words) if is_mutating(words) else method


# Methods that need AV Main: in AV Lite they raise `edition_required` with the way to install it.
MAIN_METHODS = (
    "run_start",
    "run_finish",
    "sweep_create",
    "sweep_run",
    "card",
    "repro_check",
    "quant_metrics",
    "quant_backtest",
    "context_note",
    "handoff_dict",
    "publish_handoff",
    "improver_register",
    "improver_current",
    "improver_use",
    "improver_show",
    "improver_lineage",
    "improver_propose",
    "improver_review",
    "improver_apply",
    "improver_promote",
    "improver_rollback",
    "canary_run",
    "freeze_status",
    "freeze_set",
    "eval_show",
    "eval_freeze",
    "eval_score",
    "eval_reveal",
    "budget_set",
    "budget_show",
    "budget_consume",
    "plan_create",
    "plan_attach",
    "review_submit",
    "critique_add",
    "critique_finalize",
    "lessons_update",
    "lessons_show",
    "blackboard_post",
    "blackboard_resolve",
    "strategy_add",
    "lineage_link",
    "search_runs",
    "sandbox_run",
    "sandbox_status",
    "tool_manifest_set",
)


def _needs_main(method):
    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        from av_engine import editions

        if editions.is_lite():
            raise error_from_code("edition_required", editions.requirement_message(f"Repo.{method.__name__}()"))
        return method(self, *args, **kwargs)

    # `__wrapped__` marks the methods that record an agent action (`_recording`); don't add it to others.
    if not hasattr(method, "__wrapped__"):
        del wrapper.__wrapped__
    return wrapper


@functools.cache
def _area_function(entry: str, name: str):
    module, _, class_name = entry.partition(":")
    method = _recording(name, getattr(getattr(importlib.import_module(module), class_name), name))
    return _needs_main(method) if name in MAIN_METHODS else method


class _AreaMethod:
    """One method an area declares for `Repo`. Its module is imported when the method is first asked for, so that
    `import av_sdk` loads no area."""

    def __init__(self, entry: str, name: str):
        self.entry, self.name = entry, name

    def __get__(self, repo: Any, owner: type) -> Any:
        method = _area_function(self.entry, self.name)
        return method if repo is None else method.__get__(repo, owner)


for _name, _entry in SDK_METHODS.items():
    if _name not in vars(Repo):
        setattr(Repo, _name, _AreaMethod(_entry, _name))
del _name, _entry
