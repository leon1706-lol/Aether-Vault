"""`av_core.operations.run` is the one way into an area, and `av_core.area` is how an area declares itself."""
from __future__ import annotations

import sys
import types
from dataclasses import dataclass, replace

import pytest

from av_core import errors, operations
from av_core.area import Area, Command, Operation, Screen, problems
from av_core.errors import AVError


@dataclass
class Ask:
    word: str = "hello"


def shout(request, context):
    return request.word.upper()


READ = Operation(id="echo.say", run="service:shout", takes=Ask, gives=str)
CHANGE = Operation(id="echo.keep", run="service:shout", takes=Ask, gives=str, effects=("writes_vault",), kinds=("Note",),
                   scope="echo:write", feature="echo_feature")


def recorder(**more):
    seen = {"events": [], "audit": [], "plan": [], "policy": []}
    context = operations.Context(
        record=lambda operation, request, result: seen["events"].append((operation.id, result)),
        audit=lambda operation, caller, outcome: seen["audit"].append((operation.id, caller, outcome)),
        check_plan=seen["plan"].append,
        check_policy=lambda operation, request: seen["policy"].append(operation.id), **more)
    return context, seen


def test_a_read_runs_without_event_or_audit():
    context, seen = recorder()
    assert operations.run(READ, Ask(), context, service=shout) == "HELLO"
    assert seen == {"events": [], "audit": [], "plan": [], "policy": ["echo.say"]}


def test_a_change_writes_the_event_and_the_audit_line_after_the_checks():
    context, seen = recorder()
    assert operations.run(CHANGE, Ask("x"), context, service=shout) == "X"
    assert seen == {"events": [("echo.keep", "X")], "audit": [("echo.keep", "local", "ok")], "plan": ["echo_feature"],
                    "policy": ["echo.keep"]}


def test_without_hooks_the_service_simply_runs():
    assert operations.run(CHANGE, Ask("y"), service=shout) == "Y"


def test_a_repository_from_a_newer_av_is_only_read():
    def newer():
        raise AVError("format_unsupported", "made by a newer av")

    context, seen = recorder(check_writable=newer)
    assert operations.run(READ, Ask(), context, service=shout) == "HELLO"
    with pytest.raises(AVError) as refused:
        operations.run(CHANGE, Ask(), context, service=shout)
    assert refused.value.code == "format_unsupported" and seen["events"] == []

    @dataclass
    class Look:
        dry_run: bool = True

    assert operations.run(replace(CHANGE, takes=Look), Look(), context, service=lambda *_: "would") == "would"


def test_the_wrong_request_type_is_refused():
    with pytest.raises(AVError) as refused:
        operations.run(READ, "hello", service=shout)
    assert (refused.value.code, refused.value.exit_code) == ("validation", errors.EXIT_VALIDATION)


def test_a_missing_right_is_refused_and_still_audited():
    context, seen = recorder(scopes=frozenset({"read"}), caller="ada")
    with pytest.raises(AVError) as refused:
        operations.run(CHANGE, Ask(), context, service=shout)
    assert refused.value.code == "scope_denied" and refused.value.data == {"scope": "echo:write"}
    assert seen["events"] == [] and seen["audit"] == [("echo.keep", "ada", "scope_denied")]


def test_a_named_operation_needs_the_scope_by_name_and_a_signed_in_caller():
    named = replace(CHANGE, named=True)
    for context in (operations.Context(),                                              # the "*" of an open registry
                    operations.Context(scopes=frozenset({"echo:write"}))):              # listed, but nobody signed in
        with pytest.raises(AVError) as refused:
            operations.run(named, Ask(), context, service=shout)
        assert refused.value.code == "scope_denied"
    assert operations.run(named, Ask(), operations.Context(scopes=frozenset({"echo:write"}), named=True), service=shout) == "HELLO"


def test_a_failing_service_records_nothing_and_audits_the_failure():
    context, seen = recorder()

    def broken(request, context):
        raise RuntimeError("no")

    with pytest.raises(RuntimeError):
        operations.run(CHANGE, Ask(), context, service=broken)
    assert seen["events"] == [] and seen["audit"] == [("echo.keep", "local", "error")]


def test_the_service_is_imported_from_the_area(monkeypatch):
    module = types.ModuleType("av_areas.echo.service")
    module.shout = shout
    for name in ("av_areas", "av_areas.echo"):
        monkeypatch.setitem(sys.modules, name, sys.modules.get(name) or types.ModuleType(name))
    monkeypatch.setitem(sys.modules, "av_areas.echo.service", module)
    assert operations.run(READ, Ask("z")) == "Z"


def test_an_unknown_code_counts_as_validation():
    assert errors.exit_code("nothing_like_it") == errors.EXIT_VALIDATION
    assert errors.exit_code("policy_denied") == 16
    assert str(AVError("frozen", "paused")) == "paused"


def _area(**more) -> Area:
    return Area(**{"name": "echo", "edition": "main", "kinds": ("Note",), "scopes": ("echo:write",), "operations": (READ, CHANGE), **more})


def test_a_complete_declaration_has_no_problems():
    assert problems(_area()) == []


@pytest.mark.parametrize("area, says", [
    (_area(name="no-name", operations=()), "identifier"),
    (_area(edition="pro"), "unknown edition"),
    (_area(commands=(Command("say", "say", "pro"),)), "unknown edition"),
    (_area(screens=(Screen("/x", "g", "l", "pro"),)), "unknown edition"),
    (_area(operations=(replace(READ, id="other.say"),)), "must be named"),
    (_area(operations=(READ, READ)), "declared twice"),
    (_area(operations=(replace(READ, run="shout"),)), "module:function"),
    (_area(operations=(replace(READ, effects=("magic",)),)), "unknown effect"),
    (_area(operations=(replace(READ, cost="free"),)), "unknown effect or cost"),
    (_area(scopes=(), operations=(CHANGE,)), "not declared"),
    (_area(operations=(replace(READ, named=True),)), "needs a scope"),
    (_area(kinds=(), operations=(CHANGE,)), "does not declare"),
    (_area(operations=(replace(CHANGE, kinds=()),)), "say why"),
])
def test_each_mistake_is_reported(area, says):
    assert any(says in problem for problem in problems(area)), problems(area)


def test_a_known_scope_needs_no_declaration():
    assert problems(_area(operations=(replace(READ, scope="read"),)), frozenset({"read"})) == []
