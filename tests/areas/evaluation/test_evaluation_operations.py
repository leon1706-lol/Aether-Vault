"""The evaluation area through `operations.run`, the SDK and the parts of its commands no other test reaches."""
from __future__ import annotations

import json

import pytest
from click.testing import CliRunner

from av_areas.evaluation import area, contracts, rules
from av_areas.evaluation.command import policy as policy_command
from av_areas.evaluation.service import budget as budget_service
from av_areas.evaluation.service import canary as canary_service
from av_areas.evaluation.service import packs as packs_service
from av_areas.evaluation.service import policy as policy_service
from av_cli.main import cli
from av_core import operations
from av_core.errors import AVError
from av_sdk import Repo


def _run(operation, request, root=None):
    return operations.run(operation, request, operations.Context(root=root))


class _Answer:
    def __init__(self, status, body):
        self.status_code, self._body, self.text = status, body, json.dumps(body)

    def json(self):
        return self._body


class _Registry:
    """A registry that answers by the end of the address and remembers what it was asked."""

    server_url = "http://reg"

    def __init__(self):
        self.answers, self.asked, self.session = {}, [], self

    def server_available(self):
        return True

    def upload_object(self, path, object_id):
        return True

    def _ask(self, method, url, kwargs):
        self.asked.append((method, url[len(self.server_url):], kwargs.get("json")))
        status, body = self.answers.get((method, url[len(self.server_url):]), (404, {}))
        return _Answer(status, body)

    def get(self, url, **kwargs):
        return self._ask("get", url, kwargs)

    def post(self, url, **kwargs):
        return self._ask("post", url, kwargs)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    return Repo.init(tmp_path)


@pytest.fixture
def registry(repo, monkeypatch):
    fake = _Registry()
    monkeypatch.setattr("av_engine.remote.registry", lambda root: fake)
    monkeypatch.setattr("av_engine.remote.require_online", lambda root, why: fake)
    return fake


def test_every_operation_resolves_to_a_service_function():
    assert all(callable(operations.resolve(operation)) for operation in area.AREA.operations)
    assert operations.resolve(area.PUBLISH_PACK) is packs_service.publish
    assert operations.resolve(area.SPEND_BUDGET) is budget_service.consume


def test_the_rules_keep_their_names_of_1_16():
    from av_cli import policy_gate
    from av_server import budget_rules

    assert policy_gate is rules and budget_rules is rules


def test_an_operation_without_a_repository_says_so(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(AVError) as caught:
        _run(area.LIST_POLICIES, contracts.Nothing())
    assert caught.value.code == "not_a_repo"


def test_the_sdk_reaches_the_registry_through_the_operations(repo, registry):
    registry.answers = {
        ("get", "/api/eval/suites/s"): (200, {"id": "s"}),
        ("post", "/api/eval/suites/s/freeze"): (200, {"frozen": True}),
        ("post", "/api/eval/results"): (201, {"id": 1}),
        ("post", "/api/eval/results/1/reveal"): (200, {"score": {"a": 1}}),
        ("post", "/api/budgets"): (200, {"id": "b"}),
        ("get", "/api/budgets/b"): (200, {"id": "b"}),
        ("post", "/api/reviews"): (201, {"id": "r", "decision": "approve"}),
    }
    assert repo.eval_show("s") == {"id": "s"}
    assert repo.eval_freeze("s") == {"frozen": True}
    assert repo.eval_score("s", score={"a": 1}) == {"id": 1}
    assert repo.eval_reveal(1) == {"score": {"a": 1}}
    assert repo.budget_set("run-1", step_limit=5) == {"id": "b"}
    assert repo.budget_show("b") == {"id": "b"}
    assert repo.review_submit("imp", "approve")["id"] == "r"
    sent = [body for method, path, body in registry.asked if path == "/api/eval/results"]
    assert sent[0]["score"] == {"a": 1} and sent[0]["suite_id"] == "s"


def test_rolling_back_a_pack_publishes_the_one_before_it(repo, registry):
    packs = [{"id": "new", "object_id": "o2"}, {"id": "old", "object_id": "o1"}]
    registry.answers = {("get", "/api/policy-packs"): (200, {"policy_packs": packs}),
                        ("post", "/api/policy-packs"): (201, {"id": "newest"})}
    assert policy_command.rollback_policy_pack(repo.path) == {
        "rolled_back": True, "pack_id": "newest", "restored_from": "old", "replaced": "new"}
    assert registry.asked[-1][2]["object_id"] == "o1" and registry.asked[-1][2]["prev_id"] == "new"
    registry.answers[("get", "/api/policy-packs")] = (200, {"policy_packs": packs[:1]})
    assert _run(area.ROLLBACK_PACK, contracts.Nothing(), repo.path)["rolled_back"] is False


def test_a_refused_canary_answer_does_not_count_as_passed(repo, registry):
    assert canary_service.latest_canary_passed(repo.path, registry, "p", "i") is False


def test_canary_command_lines(repo, registry, tmp_path):
    runner = CliRunner()
    suite = tmp_path / "suite.json"
    suite.write_text(json.dumps({"checks": [{"metric": "loss", "op": "<", "threshold": 1}]}), encoding="utf-8")
    assert "No canary suites" in runner.invoke(cli, ["canary", "list"]).output
    assert "registered (1 checks)" in runner.invoke(cli, ["canary", "register", "smoke", str(suite)]).output
    assert "smoke: " in runner.invoke(cli, ["canary", "list"]).output
    failed = runner.invoke(cli, ["canary", "run", "smoke"])
    assert failed.exit_code == 15 and "Canary 'smoke': FAIL" in failed.output and "[FAIL] loss" in failed.output
    (tmp_path / "a.txt").write_text("1", encoding="utf-8")
    assert runner.invoke(cli, ["add", "a.txt"]).exit_code == 0
    assert runner.invoke(cli, ["commit", "-m", "m", "--no-upload", "--metric", "loss=0.5"]).exit_code == 0
    passed = runner.invoke(cli, ["canary", "run", "smoke"])
    assert passed.exit_code == 0 and "Canary 'smoke': PASS" in passed.output
    suite.write_text("{not json", encoding="utf-8")
    broken = runner.invoke(cli, ["--output", "json", "canary", "register", "bad", str(suite)])
    assert broken.exit_code == 15 and "not valid JSON" in json.loads(broken.output)["error"]["message"]


def test_a_budget_within_its_limit_is_reported(repo, registry):
    registry.answers = {("post", "/api/budgets/b/consume"): (200, {
        "exhausted": False, "compute_seconds_used": 1.0, "storage_bytes_used": 2, "steps_used": 3})}
    result = CliRunner().invoke(cli, ["budget", "consume", "b", "--steps", "3"])
    assert result.exit_code == 0 and "Recorded. compute=1.0 storage=2 steps=3" in result.output


def test_a_baseline_that_is_no_number_denies(repo):
    policy = {"metric": "loss", "op": "<", "baseline_ref": "main"}
    allowed, reason = rules.evaluate(policy, {"loss": 1}, {"loss": "low"})
    assert not allowed and "is not a number" in reason


def test_metrics_are_not_found_behind_a_commit_that_is_missing(repo):
    (repo.path / ".av" / "refs" / "heads" / "gone").write_text("0" * 64, encoding="utf-8")
    assert policy_service.latest_metrics_for_ref(repo.path, "gone") is None


def test_the_decision_names_the_signature_rule(repo, tmp_path, monkeypatch):
    (tmp_path / "a.txt").write_text("1", encoding="utf-8")
    repo.add("a.txt")
    head = repo.commit("m", metrics={"loss": 0.1}, no_upload=True)["hash"]
    _run(area.SET_POLICY, contracts.SetPolicy("main", require_signature=True), repo.path)
    refused = _run(area.DECIDE_PROMOTION, contracts.DecidePromotion(head), repo.path)
    assert refused["rule"] == "require_signature" and not refused["allowed"]
    monkeypatch.setattr(policy_service, "candidate_is_signed", lambda root, ref: (True, "ok"))
    accepted = _run(area.DECIDE_PROMOTION, contracts.DecidePromotion(head), repo.path)
    assert accepted["allowed"] and accepted["reason"] == "require_signature: candidate is validly signed"
    forced = _run(area.DECIDE_PROMOTION, contracts.DecidePromotion(head, force=True), repo.path)
    assert forced["rule"] == "force" and forced["armed"]


def test_a_canary_run_in_json_exits_with_the_result(repo, registry, tmp_path):
    runner = CliRunner()
    suite = tmp_path / "suite.json"
    suite.write_text(json.dumps({"checks": [{"metric": "loss", "threshold": 1}]}), encoding="utf-8")
    text = runner.invoke(cli, ["--output", "json", "canary", "register", "smoke", str(suite)])
    assert json.loads(text.output)["data"]["checks"] == 1
    failed = runner.invoke(cli, ["--output", "json", "canary", "run", "smoke"])
    assert failed.exit_code == 15 and json.loads(failed.output)["data"]["passed"] is False
    (tmp_path / "a.txt").write_text("1", encoding="utf-8")
    assert runner.invoke(cli, ["add", "a.txt"]).exit_code == 0
    assert runner.invoke(cli, ["commit", "-m", "m", "--no-upload", "--metric", "loss=0.5"]).exit_code == 0
    passed = runner.invoke(cli, ["--output", "json", "canary", "run", "smoke"])
    assert passed.exit_code == 0 and json.loads(passed.output)["data"]["passed"] is True
    suite.write_text("[]", encoding="utf-8")
    assert runner.invoke(cli, ["canary", "register", "bad", str(suite)]).exit_code == 15


def test_a_passed_canary_counts_and_a_spend_over_the_limit_carries_the_budget(repo, registry):
    registry.answers = {
        ("get", "/api/canary-results"): (200, {"canary_results": [{"passed": True}]}),
        ("post", "/api/budgets/b/consume"): (200, {"exhausted": True, "exceeded_dims": ["steps"],
                                                   "stopped_runs": ["r1"]}),
    }
    assert canary_service.latest_canary_passed(repo.path, registry, "p", "i") is True
    with pytest.raises(Exception, match="Stopped runs: r1"):
        repo.budget_consume("b", steps=2)


def test_a_history_without_metrics_has_none(repo, tmp_path):
    (tmp_path / "a.txt").write_text("1", encoding="utf-8")
    repo.add("a.txt")
    head = repo.commit("m", no_upload=True)["hash"]
    assert policy_service.resolve_ref_ancestor(repo.path, None) == head
    assert policy_service.latest_metrics_for_ref(repo.path, "HEAD") is None
