"""The one way into an area. `run()` checks the request, the right, the plan and the policy, runs the service, writes the
lifecycle event and the audit line, and returns the result. No surface calls a changing service any other way.
"""
from __future__ import annotations

import importlib
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from .area import Operation
from .errors import AVError


@dataclass
class Context:
    """Who calls, from where, and what the frame around the call provides. A hook left at None is not asked."""

    caller: str = "local"
    named: bool = False                          # signed in as a person or service, not an open registry's anyone
    scopes: frozenset[str] = frozenset({"*"})   # this computer's own user may do everything on it
    edition: str = "main"
    root: Path | None = None
    check_writable: Callable[[], None] | None = None         # refuses to change a repository made by a newer av
    check_plan: Callable[[str], None] | None = None          # raises AVError("plan_required", ...)
    check_policy: Callable[[Operation, object], None] | None = None  # raises AVError("policy_denied", ...)
    record: Callable[[Operation, object, object], None] | None = None  # the lifecycle event
    audit: Callable[[Operation, str, str], None] | None = None  # operation, caller, outcome
    extra: dict = field(default_factory=dict)


def resolve(operation: Operation) -> Callable:
    """The service function an operation names; imported when it is first run."""
    module, _, name = operation.run.partition(":")
    return getattr(importlib.import_module(f"av_areas.{operation.area}.{module}"), name)


def check(operation: Operation, request: object, context: Context) -> None:
    if not isinstance(request, operation.takes):
        raise AVError("validation", f"{operation.id} takes a {operation.takes.__name__}, got {type(request).__name__}")
    held = operation.scope in context.scopes
    if operation.scope and not held and (operation.named or "*" not in context.scopes):
        raise AVError("scope_denied", f"{operation.id} needs the right {operation.scope!r}", {"scope": operation.scope})
    if operation.named and not context.named:
        raise AVError("scope_denied", f"{operation.id} needs a signed-in caller", {"scope": operation.scope})
    if operation.changes_something and context.check_writable and not getattr(request, "dry_run", False):
        context.check_writable()
    if operation.feature and context.check_plan:
        context.check_plan(operation.feature)
    if context.check_policy:
        context.check_policy(operation, request)


def run(operation: Operation, request: object, context: Context | None = None, *, service: Callable | None = None):
    context = context or Context()
    outcome = "ok"
    try:
        check(operation, request, context)
        result = (service or resolve(operation))(request, context)
        if operation.changes_something and context.record:
            context.record(operation, request, result)
        return result
    except AVError as error:
        outcome = error.code
        raise
    except BaseException:
        outcome = "error"
        raise
    finally:
        # a refused or failed change is worth knowing about too
        if operation.changes_something and context.audit:
            context.audit(operation, context.caller, outcome)
