"""av_sdk.Repo's thin registry wrappers: success body passthrough and the error each status maps to."""
import json

import pytest
from click.testing import CliRunner

from av_sdk import Repo, SDKError
from python.av_cli.main import cli


class Resp:
    def __init__(self, status, body):
        self.status_code, self._body = status, body
        self.text = json.dumps(body)

    def json(self):
        return self._body


class Session:
    def __init__(self, status, body):
        self.status, self.body, self.calls = status, body, []

    def _reply(self, kind, url, **kw):
        self.calls.append((kind, url, kw))
        return Resp(self.status, self.body)

    def get(self, url, **kw):
        return self._reply("get", url, **kw)

    def post(self, url, **kw):
        return self._reply("post", url, **kw)


class FakeClient:
    server_url = "http://reg"

    def __init__(self, status, body):
        self.session = Session(status, body)
        self.uploaded = True

    def server_available(self):
        return True

    def upload_object(self, path, object_id):
        return self.uploaded

    def download_object(self, object_id, path):
        return False


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert CliRunner().invoke(cli, ["init", "--mode", "local", "--yes", "--no-repl"]).exit_code == 0
    r = Repo(str(tmp_path))
    monkeypatch.setattr(Repo, "_cfg", lambda self: {"project_id": "proj"})
    return r


def wire(monkeypatch, status, body=None):
    client = FakeClient(status, body if body is not None else {})
    monkeypatch.setattr("av_engine.remote.require_online", lambda root, why: client)
    monkeypatch.setattr("av_engine.remote.registry", lambda root: client)
    return client


# (method name, args, kwargs, ok status, ok body)
OK_CASES = [
    ("freeze_set", (True,), {"reason": "r"}, 200, {"frozen": True}),
    ("eval_show", ("s1",), {}, 200, {"id": "s1"}),
    ("eval_freeze", ("s1",), {}, 200, {"frozen": True}),
    ("eval_score", ("s1",), {"run_id": "r", "score": {"a": 1}}, 201, {"id": 1}),
    ("eval_reveal", (4,), {}, 200, {"revealed": True}),
    ("budget_set", ("r1",), {"step_limit": 3}, 201, {"id": "b"}),
    ("budget_show", ("b",), {}, 200, {"id": "b"}),
    ("plan_attach", ("p", "r"), {}, 200, {"ok": 1}),
    ("review_submit", ("i", "approve"), {"comment": "c"}, 201, {"id": "rv"}),
    ("critique_add", ("i", "weak"), {}, 201, {"id": "c"}),
    ("critique_finalize", ("c", "resolve"), {"resolution": "x"}, 200, {"status": "resolved"}),
    ("blackboard_post", ("claim",), {"evidence": [{"a": 1}]}, 201, {"id": "e"}),
    ("blackboard_resolve", ("e",), {}, 200, {"status": "resolved"}),
    ("strategy_add", ("lora", "worked"), {"run_ids": ["r"]}, 201, {"id": "s"}),
    ("lineage_link", ("commit", "abc", "loss"), {"effect_delta": -1.0, "verified": True}, 201, {"id": 3}),
    ("search_runs", ("acc",), {"direction": "down", "min_delta": 0.1}, 200, {"matches": [{"run_id": "r"}]}),
]

# (method, args, kwargs, failing status, expected SDKError code)
ERROR_CASES = [
    ("freeze_set", (True,), {}, 403, "scope_denied"),
    ("freeze_set", (False,), {}, 500, "validation"),
    ("eval_show", ("s1",), {}, 404, "validation"),
    ("eval_freeze", ("s1",), {}, 403, "scope_denied"),
    ("eval_freeze", ("s1",), {}, 500, "validation"),
    ("eval_score", ("s1",), {}, 403, "scope_denied"),
    ("eval_score", ("s1",), {}, 500, "validation"),
    ("eval_reveal", (4,), {}, 403, "scope_denied"),
    ("eval_reveal", (4,), {}, 404, "validation"),
    ("budget_set", ("r",), {"step_limit": 1}, 422, "validation"),
    ("budget_show", ("b",), {}, 404, "validation"),
    ("plan_attach", ("p", "r"), {}, 404, "validation"),
    ("review_submit", ("i", "approve"), {}, 403, "scope_denied"),
    ("review_submit", ("i", "approve"), {}, 500, "validation"),
    ("critique_add", ("i", "x"), {}, 422, "validation"),
    ("critique_finalize", ("c", "waive"), {}, 403, "scope_denied"),
    ("critique_finalize", ("c", "waive"), {}, 409, "validation"),
    ("critique_finalize", ("c", "waive"), {}, 500, "validation"),
    ("blackboard_post", ("c",), {}, 422, "validation"),
    ("blackboard_resolve", ("e",), {}, 404, "validation"),
    ("strategy_add", ("t", "worked"), {}, 422, "validation"),
    ("lineage_link", ("commit", "a", "m"), {}, 422, "validation"),
    ("search_runs", ("m",), {}, 422, "validation"),
]


@pytest.mark.parametrize("name,args,kwargs,status,body", OK_CASES)
def test_success_returns_the_registry_body(repo, monkeypatch, name, args, kwargs, status, body):
    client = wire(monkeypatch, status, body)
    result = getattr(repo, name)(*args, **kwargs)
    assert result == (body["matches"] if name == "search_runs" else body)
    assert client.session.calls


@pytest.mark.parametrize("name,args,kwargs,status,code", ERROR_CASES)
def test_failures_map_to_sdk_error_codes(repo, monkeypatch, name, args, kwargs, status, code):
    wire(monkeypatch, status, {"detail": "no"})
    with pytest.raises(SDKError) as err:
        getattr(repo, name)(*args, **kwargs)
    assert err.value.code == code


def test_review_of_own_proposal_explains_itself(repo, monkeypatch):
    wire(monkeypatch, 422, {"detail": "A target's own proposer cannot review it"})
    with pytest.raises(SDKError, match="another identity"):
        repo.review_submit("i", "approve")


def test_budget_set_needs_a_limit(repo):
    with pytest.raises(SDKError, match="at least one"):
        repo.budget_set("r")


def test_budget_consume_flags_exhaustion(repo, monkeypatch):
    wire(monkeypatch, 200, {"exhausted": False, "steps_used": 1})
    assert repo.budget_consume("b", steps=1)["steps_used"] == 1
    wire(monkeypatch, 200, {"exhausted": True, "exceeded_dims": ["steps", "compute"]})
    with pytest.raises(SDKError, match="exhausted on: steps, compute") as err:
        repo.budget_consume("b")
    assert err.value.code == "budget_exhausted"
    wire(monkeypatch, 500, {})
    with pytest.raises(SDKError, match="Could not record spend"):
        repo.budget_consume("b")


def test_plan_and_lessons_upload_then_register(repo, monkeypatch):
    client = wire(monkeypatch, 201, {"status": "created", "id": "p1"})
    out = repo.plan_create({"steps": [1]})
    assert out["id"] == "p1" and len(out["object_id"]) == 64
    out = repo.lessons_update({"lesson": "x"})
    assert out["id"] == "p1"
    client.uploaded = False
    for call in (lambda: repo.plan_create({"a": 1}), lambda: repo.lessons_update({"a": 1})):
        with pytest.raises(SDKError) as err:
            call()
        assert err.value.code == "unreachable_queued"
    client.uploaded = True
    client.session.status = 500
    for call in (lambda: repo.plan_create({"b": 1}), lambda: repo.lessons_update({"b": 1})):
        with pytest.raises(SDKError, match="Registry rejected"):
            call()


def test_lessons_show_reads_the_object(repo, monkeypatch):
    from av_engine import casobj

    object_id = casobj.write_object(repo.path, {"k": "v"})
    wire(monkeypatch, 200, {"object_id": object_id, "id": "l"})
    shown = repo.lessons_show()
    assert shown["document"] == {"k": "v"}
    wire(monkeypatch, 404, {})
    assert repo.lessons_show(project_id="other") is None
    wire(monkeypatch, 200, {"object_id": "f" * 64})
    assert repo.lessons_show()["document"] is None


def test_tool_manifest_set_updates_and_publishes(repo, monkeypatch):
    out = repo.tool_manifest_set("imp", writable_paths=["out/"], network="none", network_destinations=["x"], gpu=True)
    assert out["manifest"]["writable_paths"] == ["out/"] and out["manifest"]["gpu"] is True and out["published_id"] is None
    client = wire(monkeypatch, 201, {"id": "m1"})
    assert repo.tool_manifest_set("imp", publish=True)["published_id"] == "m1"
    client.uploaded = False
    with pytest.raises(SDKError) as err:
        repo.tool_manifest_set("imp", publish=True)
    assert err.value.code == "unreachable_queued"
    client.uploaded = True
    client.session.status = 422
    with pytest.raises(SDKError, match="rejected the manifest"):
        repo.tool_manifest_set("imp", publish=True)


def test_freeze_status_reads_local_state(repo):
    assert repo.freeze_status() == {"frozen": False, "reason": None} or repo.freeze_status()["frozen"] is False
