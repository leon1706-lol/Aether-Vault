"""The integrations area through `operations.run` and the command line: the parts no older test reaches."""
from __future__ import annotations

import importlib
import json
from types import SimpleNamespace

import pytest
import requests
from click.testing import CliRunner

from av_areas.integrations import area, contracts
from av_areas.integrations.command import migrate_common, migrate_look
from av_areas.integrations.service.refusals import guarded
from av_cli.main import cli
from av_core import operations
from av_core.errors import AVError
from av_integrations.migration.state import MigrationError
from av_integrations.plugins import PluginRefused
from av_plugin_sdk.errors import PluginError


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    assert CliRunner().invoke(cli, ["init", "--mode", "local", "--yes", "--no-repl"]).exit_code == 0
    return tmp_path


def _context(**extra):
    return operations.Context(extra=extra)


@pytest.mark.parametrize("old, new", [
    ("av_cli.cmd_bridge", "av_areas.integrations.command.bridge"),
    ("av_cli.cmd_certificate", "av_areas.integrations.command.certificate"),
    ("av_cli.cmd_connection", "av_areas.integrations.command.connection"),
    ("av_cli.cmd_migrate_org", "av_areas.integrations.command.migrate_org"),
    ("av_cli.cmd_migrate_out", "av_areas.integrations.command.migrate_out"),
    ("av_cli.cmd_migrate_run", "av_areas.integrations.command.migrate_run"),
    ("av_cli.cmd_plugin", "av_areas.integrations.command.plugin"),
    ("av_cli.cmd_webhooks", "av_areas.integrations.command.webhooks"),
    ("av_cli.machine", "av_engine.machine"),
    ("av_server.migration_policy", "av_integrations.rules.company"),
    ("av_server.migration_routes", "av_areas.integrations.server.routes.migration"),
    ("av_server.migration_rules", "av_integrations.rules.organisation"),
])
def test_the_names_of_1_16_are_the_moved_modules(old, new):
    assert importlib.import_module(old) is importlib.import_module(new)


def test_the_machine_keeps_the_old_names_of_both_halves():
    from av_engine import hardware, machine

    assert machine.detect_hardware is hardware.detect_hardware and machine.export_transfer


def test_the_look_commands_are_the_ones_migrate_shows():
    from av_areas.integrations.command.migrate import migrate

    assert migrate.commands["sources"] is migrate_look.sources
    assert migrate_common.plan_options(lambda: None)


@pytest.mark.parametrize("error, code, said", [
    (PluginRefused("Not signed.", reason="signature", next_step="Ask the publisher."), "plugin_refused",
     "Not signed. Ask the publisher."),
    (MigrationError("no such migration"), "validation", "no such migration"),
    (PluginError("Bad manifest.", next_step="Fix it."), "validation", "Bad manifest. Fix it."),
    (ValueError("bad value"), "validation", "bad value"),
    (OSError("disk"), "validation", "disk"),
])
def test_what_the_engine_raises_becomes_a_documented_refusal(error, code, said):
    def work():
        raise error

    with pytest.raises(AVError) as caught:
        guarded(work)
    assert caught.value.code == code and caught.value.message == said


def test_several_projects_stop_when_not_confirmed(tmp_path):
    (tmp_path / "one").mkdir()
    (tmp_path / "one" / "a.txt").write_text("a")
    chosen = operations.run(area.PLAN_OPTIONS, contracts.PlanOptions({
        "mode": "history", "select": (), "since": "", "verify": "full", "connection": "", "rename": ()}), _context())
    request = contracts.SeveralProjects((str(tmp_path / "one"),), chosen, None, False, "", 1, 0, (), "pin", False)
    done = operations.run(area.RUN_SEVERAL, request, _context(confirm=lambda planned: False))
    assert done == {"stopped": True} and not (tmp_path / "one" / ".av").exists()


def test_a_certificate_that_is_not_there_is_refused(repo):
    result = CliRunner().invoke(cli, ["--output", "json", "migrate", "certificate", "show", "missing.json"])
    assert result.exit_code == 15, result.output
    body = json.loads(result.output)
    assert body["meta"]["command"] == "migrate certificate show" and "there is no file" in body["error"]["message"]


class _Refused(Exception):
    av_code = "account_locked"


def _registry_answering(answer):
    def request(method, url, **rest):
        if isinstance(answer, Exception):
            raise answer
        return answer

    return lambda root: SimpleNamespace(server_url="http://registry.invalid", session=SimpleNamespace(request=request))


def test_a_refusal_of_the_client_passes_through_and_a_purge_asks_nothing_without_a_hook(tmp_path, monkeypatch):
    from av_areas.integrations.service import webhooks

    context = _context(repo=lambda: tmp_path)
    monkeypatch.setattr(webhooks.remote, "registry", _registry_answering(_Refused("locked")))
    with pytest.raises(_Refused):
        webhooks.purge(contracts.PurgeDeliveries("dead"), context)
    monkeypatch.setattr(webhooks.remote, "registry", _registry_answering(SimpleNamespace(json=lambda: {"deleted": 2})))
    assert webhooks.purge(contracts.PurgeDeliveries("dead", "w1"), context) == {"deleted": 2}


def test_company_operations_work_without_hooks_and_optional_fields(monkeypatch):
    from av_areas.integrations.service import organisation

    sent = []
    monkeypatch.setattr(organisation, "_call",
                        lambda context, what, method, path, missing="", **request: sent.append((path, request)) or {})
    monkeypatch.setattr(organisation.accounts_store, "connection", lambda name: {"kind": "huggingface"})
    monkeypatch.setattr(organisation.accounts_store, "connection_secret", lambda name: "")
    organisation.share_connection(contracts.ShareConnection("hub"), _context())
    organisation.schedule(contracts.ScheduleBatch("b1"), _context())
    organisation.apply_permissions(contracts.ApplyPermissions("j1"), _context())
    assert [request["json"] for _path, request in sent] == [
        {"name": "hub", "kind": "huggingface", "url": "", "options": {}}, {}, {}]


@pytest.mark.parametrize("error, refused", [
    (requests.ConnectionError("down"), "unreachable_queued"), (RuntimeError("broken"), None)])
def test_a_worker_says_what_stopped_it_and_raises_what_it_does_not_know(tmp_path, monkeypatch, error, refused):
    from av_areas.integrations.service import organisation

    def run(*args, **rest):
        raise error

    monkeypatch.setattr(organisation.worker, "run", run)
    request = contracts.RunWorker("http://127.0.0.1:9", "token", work=str(tmp_path))
    with pytest.raises(AVError if refused else RuntimeError) as caught:
        organisation.work(request, _context())
    if refused:
        assert caught.value.code == refused


def test_changes_go_ahead_when_no_one_asks_to_confirm_them(tmp_path, monkeypatch):
    from av_areas.integrations.service import bridges, plugins, sources, upkeep

    monkeypatch.setattr(upkeep.engine, "rollback", lambda root, identifier: {"id": identifier})
    assert upkeep.rollback(contracts.OneMigration(str(tmp_path), "mig_1"), _context()) == {"id": "mig_1"}
    monkeypatch.setattr(sources.export, "check", lambda *args, **rest: {"not_carried": []})
    dry = contracts.WriteOut(str(tmp_path), "filesystem", str(tmp_path / "out"), dry_run=True)
    assert sources.write_out(dry, _context())["not_carried"] == []
    assert bridges._confirm(_context(), "Heading", {}) is None
    assert plugins._confirmed(_context(), None) is None


def test_the_dvc_server_serves_without_a_listener_for_its_address(tmp_path, monkeypatch):
    from av_areas.integrations.service import bridges
    from av_integrations.bridges import dvc_server

    served = []

    class Server:
        def __init__(self, repo, port, token):
            pass

        def serve_forever(self):
            served.append(True)
            raise KeyboardInterrupt

        def close_session(self):
            pass

        def server_close(self):
            pass

    state = tmp_path / "state.json"
    state.write_text(json.dumps({"repo": str(tmp_path), "port": 1, "token": "t"}))
    monkeypatch.setattr(bridges, "_project", lambda *args: tmp_path)
    monkeypatch.setattr(bridges, "_dvc_state", lambda project: state)
    monkeypatch.setattr(dvc_server, "DvcServer", Server)
    bridges.serve(contracts.Folder(str(tmp_path)), _context())
    assert served == [True]


def test_a_plan_without_advice_is_still_described():
    plan = {"id": "mig_1", "source": {"platform": "folder", "location": "x"}, "revisions": 1, "files": 2, "bytes": 3,
            "refs": [], "left_out": [], "warnings": []}
    assert "Plan mig_1" in migrate_common._describe(plan) and "recommended" not in migrate_common._describe(plan)


@pytest.mark.parametrize("patch, args, said", [
    ("diff --git a b\n", ["--apply", "--yes"], "changed in commit abcdefabcdef"),
    ("", [], "Nothing to change."),
])
def test_suggested_changes_are_applied_without_asking_and_none_says_so(monkeypatch, patch, args, said):
    def run(command, operation, request, **hooks):
        if operation is area.APPLY_SUGGESTIONS:
            return {"commit": "abcdef" * 4}
        return {"data": {"files": ["a"], "notes": [], "patch": "p.patch", "commit": ""}, "diff": patch, "found": object()}

    monkeypatch.setattr(migrate_look, "_run", run)
    monkeypatch.setattr(migrate_look, "_repo", lambda command, into: "here")
    result = CliRunner().invoke(cli, ["migrate", "suggest", "mig_1", *args])
    assert result.exit_code == 0 and said in result.output, result.output


def test_an_empty_suggestion_writes_no_patch(tmp_path, monkeypatch):
    from av_areas.integrations.service import upkeep

    monkeypatch.setattr(upkeep, "State", lambda root, identifier: SimpleNamespace(status="finalised"))
    monkeypatch.setattr(upkeep.suggest, "build",
                        lambda root, lite: SimpleNamespace(changes={}, notes=[], patch=lambda: ""))
    made = upkeep.suggestions(contracts.Suggest(str(tmp_path), "mig_1"), _context())
    assert made["data"]["patch"] == "" and not list(tmp_path.iterdir())


def test_a_name_left_as_it_is_keeps_the_plan(monkeypatch):
    from av_areas.integrations.command import migrate_run

    conflicts = [{"kind": "other"}, {"kind": "name", "name": "a b", "reason": "has a space", "source": "a b"}]
    monkeypatch.setattr(migrate_run, "_run", lambda *args, **hooks: {"conflicts": conflicts})
    monkeypatch.setattr(migrate_run.click, "prompt", lambda *args, **rest: "")
    plan = {"options": {"rename": {}}}
    assert migrate_run._solve("migrate guided", None, plan, "x", "") is plan


@pytest.mark.parametrize("prefix, asked", [(["--output", "json"], 0), ([], 1)])
def test_resume_lists_the_steps_to_come_only_for_a_person_and_none_prints_nothing(monkeypatch, prefix, asked):
    from av_areas.integrations.command import migrate_run

    done, steps = [], []
    monkeypatch.setattr(migrate_run, "_repo", lambda command, into: "here")
    monkeypatch.setattr(migrate_run, "_execute", lambda command, root, identifier, **rest: done.append(identifier))
    monkeypatch.setattr(migrate_run, "_run", lambda *args, **hooks: steps.append(args) or {"steps": []})
    result = CliRunner().invoke(cli, [*prefix, "migrate", "resume", "mig_1"])
    assert result.exit_code == 0 and done == ["mig_1"] and len(steps) == asked and "will " not in result.output


def test_a_webhook_without_deliveries_is_shown(monkeypatch):
    from av_areas.integrations.command import webhooks

    row = {"id": "w1234567890", "url": "http://hook.invalid"}
    monkeypatch.setattr(webhooks, "_run", lambda *args, **hooks: {"webhook": row, "recent_deliveries": []})
    result = CliRunner().invoke(cli, ["webhooks", "show", "w1"])
    assert "last success: never" in result.output and "recent deliveries" not in result.output
