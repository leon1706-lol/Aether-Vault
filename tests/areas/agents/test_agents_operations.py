"""The agents area through `operations.run`, its commands and the parts no other test reaches."""
from __future__ import annotations

import json

import pytest
from click.testing import CliRunner

from av_areas.agents import area, contracts, rules
from av_areas.agents.service import incident, planning, shared, tools
from av_cli.main import cli
from av_core import operations
from av_core.errors import AVError
from av_engine.repo import load_config
from av_sdk import Repo


def _run(operation, request, root=None):
    return operations.run(operation, request, operations.Context(root=root))


class _Answer:
    def __init__(self, status, body):
        self.status_code, self._body, self.text = status, body, json.dumps(body)

    def json(self):
        return self._body


class _Registry:
    """A registry that answers by method and address and remembers what it was asked."""

    server_url = "http://reg"

    def __init__(self):
        self.answers, self.asked, self.session = {}, [], self

    def server_available(self):
        return True

    def upload_object(self, path, object_id):
        return True

    def _ask(self, method, url, kwargs):
        address = url[len(self.server_url):]
        self.asked.append((method, address, kwargs.get("json")))
        status, body = self.answers.get((method, address), (404, {}))
        return _Answer(status, body)

    def get(self, url, **kwargs):
        return self._ask("get", url, kwargs)

    def post(self, url, **kwargs):
        return self._ask("post", url, kwargs)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    assert CliRunner().invoke(cli, ["init", "--mode", "local", "--yes", "--no-repl"]).exit_code == 0
    return tmp_path


@pytest.fixture
def registry(monkeypatch):
    found = _Registry()
    monkeypatch.setattr("av_engine.remote.registry", lambda root: found)
    monkeypatch.setattr("av_engine.remote.require_online", lambda root, why: found)
    return found


def test_every_operation_of_the_area_has_a_request_and_an_effect():
    assert area.AREA.needs == ("evaluation", "vault")
    for operation in area.AREA.operations:
        assert operation.id.startswith("agents.") and operation.effects


def test_a_plan_says_what_it_should_hold():
    assert rules.plan_problems({key: [] for key in rules.PLAN_KEYS}) == []
    assert rules.plan_problems([]) and rules.plan_problems({})


def test_an_operation_without_a_repository_refuses(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(AVError) as refused:
        _run(area.ADD_NOTE, contracts.Note("x", None))
    assert refused.value.code == "not_a_repo"


def test_the_first_applied_change_has_no_version_to_fall_back_to(repo, registry):
    registry.answers[("get", "/api/change-sets/cs")] = (200, {"status": "approved", "improver_id": None})
    registry.answers[("post", "/api/improvers")] = (201, {"id": "v1"})
    registry.answers[("post", "/api/change-sets/cs/status")] = (200, {"status": "applied"})
    done = _run(area.APPLY_CHANGE, contracts.OneChangeSet("cs"), root=repo)
    assert done["previous_improver_id"] is None and done["new_improver_id"] == "v1"
    assert not (repo / ".av" / "improver" / "last_good").exists()


def test_a_context_export_without_history_or_notes(repo):
    document = _run(area.EXPORT_CONTEXT, contracts.ExportContext("md", None), root=repo)["document"]
    assert "## Metric trend" not in document and "## Agent memory" not in document


def test_the_diff_without_file_changes_names_no_files(repo):
    result = CliRunner().invoke(cli, ["context", "diff"])
    assert result.exit_code == 0 and "files:" not in result.output


def test_an_allowed_job_passes_the_manifest_check(repo):
    result = CliRunner().invoke(cli, ["tools", "manifest", "verify", "v1", "echo", "hello"])
    assert result.exit_code == 0 and "ALLOWED" in result.output


def test_the_kill_switch_keeps_its_old_name(repo, registry):
    from av_cli.cmd_freeze import freeze_guard

    freeze_guard(repo)
    with Repo(str(repo)) as r:
        assert r.freeze_status() == {"frozen": False, "reason": None}


def test_a_file_the_registry_did_not_take_is_not_registered(repo, registry):
    registry.upload_object = lambda path, object_id: False
    with pytest.raises(AVError) as refused:
        shared.upload(repo, registry, {"kind": "lessons"}, "lessons")
    assert refused.value.code == "unreachable_queued"


def test_a_manifest_that_was_never_set_allows_no_writes(repo):
    assert tools.show(contracts.OneImprover("v1"), operations.Context(root=repo))["writable_paths"] == []


def test_an_incident_freezes_and_goes_back_to_the_last_good_version(repo, registry):
    project = load_config(repo)["project_id"]
    registry.answers[("post", f"/api/freeze/{project}")] = (200, {"frozen": True})
    good = repo / ".av" / "improver"
    good.mkdir(parents=True, exist_ok=True)
    (good / "last_good").write_text("v1", encoding="utf-8")
    done = incident.rollback(contracts.Incident("broke", False, None), operations.Context(root=repo))
    assert done["rollback"]["active_improver_id"] == "v1"
    assert registry.asked[0] == ("post", f"/api/freeze/{project}", {"frozen": True, "reason": "broke"})


def test_a_plan_file_that_is_not_json_is_named(tmp_path):
    broken = tmp_path / "plan.json"
    broken.write_text("{broken", encoding="utf-8")
    with pytest.raises(AVError, match="plan.json is not valid JSON"):
        planning.read_plan(str(broken))
