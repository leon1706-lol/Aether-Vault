"""av_sdk.Repo improver/canary flows against a scripted registry: register, propose, review, apply, promote, rollback."""
import json

import pytest
from click.testing import CliRunner

from av_sdk import Repo, SDKError
from python.av_engine import casobj
from python.av_cli.main import cli


class Resp:
    def __init__(self, status, body):
        self.status_code, self._body = status, body
        self.text = json.dumps(body)

    def json(self):
        return self._body


class Registry:
    """Routes by (method, path-suffix); the first matching rule wins, anything else is a 404."""

    def __init__(self):
        self.rules = []
        self.calls = []

    def on(self, method, suffix, status, body):
        self.rules.append((method, suffix, status, body))

    def _reply(self, method, url, **kw):
        self.calls.append((method, url, kw))
        for m, suffix, status, body in self.rules:
            if m == method and url.endswith(suffix):
                return Resp(status, body)
        return Resp(404, {})

    def get(self, url, **kw):
        return self._reply("get", url, **kw)

    def post(self, url, **kw):
        return self._reply("post", url, **kw)


class FakeClient:
    server_url = "http://reg"

    def __init__(self):
        self.session = Registry()
        self.upload_ok = True
        self.available = True
        self.downloads = {}

    def server_available(self):
        return self.available

    def upload_object(self, path, object_id):
        return self.upload_ok

    def download_object(self, object_id, path):
        data = self.downloads.get(object_id)
        if data is None:
            return False
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return True


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    assert CliRunner().invoke(cli, ["init", "--mode", "local", "--yes", "--no-repl"]).exit_code == 0
    (tmp_path / "agent.py").write_text("print('x')")
    r = Repo(str(tmp_path))
    client = FakeClient()
    import av_engine.client as bare_client
    import python.av_engine.client as pkg_client

    for module in (bare_client, pkg_client):
        monkeypatch.setattr(module.VaultClient, "server_available", lambda self: False)
    monkeypatch.setattr(Repo, "_cfg", lambda self: {"project_id": "proj"})
    monkeypatch.setattr(Repo, "_online_client", lambda self: client)
    monkeypatch.setattr("av_engine.remote.require_online", lambda root, why: client)
    monkeypatch.setattr("av_engine.remote.registry", lambda root: client)
    monkeypatch.setattr(Repo, "_client", lambda self: client)
    return r, client, tmp_path


def code(exc):
    return exc.value.code


def test_register_use_current_show_and_lineage(env):
    repo, client, root = env
    client.session.on("post", "/api/improvers", 201, {"id": "imp-1"})
    made = repo.improver_register(code_paths=["agent.py"], sign=False)
    assert made["id"] == "imp-1" and made["signed"] is False and repo.improver_current() == "imp-1"
    client.session.on("get", "/api/improvers/imp-1", 200, {"id": "imp-1", "manifest_object_id": made["manifest_object_id"]})
    shown = repo.improver_show("imp-1")
    assert shown["manifest"]["kind"] == "improver_manifest"
    obj = casobj.object_path(root, made["manifest_object_id"])
    manifest_bytes = obj.read_bytes()
    obj.unlink()
    assert repo.improver_show("imp-1")["manifest"] is None
    client.downloads[made["manifest_object_id"]] = manifest_bytes
    assert repo.improver_show("imp-1")["manifest"]["kind"] == "improver_manifest"
    with pytest.raises(SDKError) as exc:
        repo.improver_show("nope")
    assert code(exc) == "validation"
    client.session.on("get", "/api/improvers/imp-1/lineage", 200, {"lineage": []})
    assert repo.improver_lineage("imp-1", depth=3) == {"lineage": []}
    assert client.session.calls[-1][2]["params"] == {"depth": 3}
    with pytest.raises(SDKError):
        repo.improver_lineage("missing")
    assert repo.improver_use("imp-2") == {"id": "imp-2"} and repo.improver_current() == "imp-2"


def test_register_failure_modes(env):
    repo, client, root = env
    client.upload_ok = False
    with pytest.raises(SDKError) as exc:
        repo.improver_register(sign=False)
    assert code(exc) == "unreachable_queued"
    client.upload_ok = True
    client.session.on("post", "/api/improvers", 400, {"detail": "bad"})
    with pytest.raises(SDKError) as exc:
        repo.improver_register(sign=False)
    assert code(exc) == "validation" and "rejected" in str(exc.value)


def test_propose_review_apply_and_rollback(env, monkeypatch):
    repo, client, root = env
    client.session.on("post", "/api/improvers", 201, {"id": "imp-1"})
    repo.improver_register(sign=False)
    client.session.on("post", "/api/change-sets", 201, {"id": "cs-1"})
    proposal = repo.improver_propose("--- a\n+++ b", "why", risk="med")
    assert proposal["id"] == "cs-1" and proposal["improver_id"] == "imp-1"
    client.upload_ok = False
    with pytest.raises(SDKError) as exc:
        repo.improver_propose("d", "r")
    assert code(exc) == "unreachable_queued"
    client.upload_ok = True
    client.session.rules.clear()
    with pytest.raises(SDKError) as exc:
        repo.improver_propose("d", "r")
    assert code(exc) == "validation" and "rejected the proposal" in str(exc.value)

    client.session.on("post", "/api/change-sets/cs-1/status", 200, {"status": "approved"})
    assert repo.improver_review("cs-1", "approved") == {"status": "approved"}
    with pytest.raises(SDKError):
        repo.improver_review("cs-9", "approved")

    with pytest.raises(SDKError) as exc:
        repo.improver_apply("cs-404")
    assert "Unknown change set" in str(exc.value)
    client.session.on("get", "/api/change-sets/cs-pending", 200, {"status": "proposed", "improver_id": "imp-1"})
    with pytest.raises(SDKError) as exc:
        repo.improver_apply("cs-pending")
    assert "not 'approved'" in str(exc.value)

    import av_cli.cmd_improver as cmd_improver

    monkeypatch.setattr(cmd_improver, "_parent_manifest_object_id", lambda c, i: "m" * 64)
    client.session.on("get", "/api/change-sets/cs-1", 200, {"status": "approved", "improver_id": "imp-1"})
    client.session.on("post", "/api/improvers", 500, {})
    with pytest.raises(SDKError) as exc:
        repo.improver_apply("cs-1")
    assert "Failed to mint" in str(exc.value)
    client.session.rules.insert(0, ("post", "/api/improvers", 201, {"id": "imp-2"}))
    client.session.on("post", "/api/change-sets/cs-1/status", 200, {"status": "applied"})
    applied = repo.improver_apply("cs-1")
    assert applied["new_improver_id"] == "imp-2" and applied["previous_improver_id"] == "imp-1"
    assert repo.improver_current() == "imp-2"
    assert repo.improver_rollback() == {"active_improver_id": "imp-1"}
    assert repo.improver_rollback("imp-9") == {"active_improver_id": "imp-9"}


def test_rollback_without_target_and_promote_without_candidate(env):
    repo, client, root = env
    with pytest.raises(SDKError) as exc:
        repo.improver_rollback()
    assert "No rollback target" in str(exc.value)
    with pytest.raises(SDKError) as exc:
        repo.improver_promote()
    assert "No candidate improver" in str(exc.value)


def test_promote_without_policy_dry_run_and_force(env, monkeypatch):
    repo, client, root = env
    plain = repo.improver_promote("imp-1", dry_run=True)
    assert plain == {"dry_run": True, "decision": "allow", "rule": None, "reason": "no improver policy armed"}
    done = repo.improver_promote("imp-1", into_branch="dev")
    assert done["allowed"] and done["into"] == "dev"

    import av_cli.cmd_improver as cmd_improver

    policy = {"require_review": True}
    monkeypatch.setattr(cmd_improver, "load_improver_policies", lambda path: {"main": policy})
    forced = repo.improver_promote("imp-1", force=True, dry_run=True)
    assert forced["rule"] == "force" and forced["decision"] == "allow"
    monkeypatch.setattr(cmd_improver, "_evaluate_improver_policy", lambda *a: (False, "needs a reviewer", "require_review"))
    denied = repo.improver_promote("imp-1", dry_run=True)
    assert denied["decision"] == "deny" and denied["rule"] == "require_review"
    with pytest.raises(SDKError) as exc:
        repo.improver_promote("imp-1")
    assert code(exc) == "review_required"
    monkeypatch.setattr(cmd_improver, "_evaluate_improver_policy", lambda *a: (False, "metric regressed", "metric"))
    with pytest.raises(SDKError) as exc:
        repo.improver_promote("imp-1")
    assert code(exc) == "policy_denied"


def test_the_registry_decision_outranks_the_local_gate(env, monkeypatch):
    repo, client, root = env
    import av_cli.cmd_improver as cmd_improver

    denial = {"allowed": False, "policy_pack_id": "p1", "rule": "require_canaries", "reason": "no passing canary"}
    monkeypatch.setattr(cmd_improver, "_server_promotion", lambda *a: denial)
    preview = repo.improver_promote("imp-1", dry_run=True)
    assert preview["decision"] == "deny" and preview["rule"] == "require_canaries"
    with pytest.raises(SDKError) as exc:
        repo.improver_promote("imp-1")
    assert code(exc) == "policy_denied"
    monkeypatch.setattr(cmd_improver, "_server_promotion", lambda *a: {**denial, "allowed": True, "rule": None, "reason": "ok"})
    assert repo.improver_promote("imp-1")["allowed"] is True


def test_freeze_blocks_self_edits(env):
    repo, client, root = env
    import av_cli.cmd_freeze as freeze_mod

    original = freeze_mod.project_frozen
    freeze_mod.project_frozen = lambda path: (True, "audit")
    try:
        for call in (lambda: repo.improver_register(sign=False), lambda: repo.improver_propose("d", "r"),
                     lambda: repo.improver_apply("cs")):
            with pytest.raises(SDKError) as exc:
                call()
            assert code(exc) == "frozen" and "audit" in str(exc.value)
    finally:
        freeze_mod.project_frozen = original


# ---- sandbox, canaries, remaining wrappers -----------------------------------------

def test_sandbox_run_status_and_manifest_violation(env, monkeypatch):
    import sys

    repo, client, root = env
    ok = repo.sandbox_run([sys.executable, "-c", "print(1)"], driver="local", timeout_secs=60)
    assert ok["isolation"] == "none"
    with pytest.raises(SDKError) as exc:
        repo.sandbox_run(["x"], driver="local", job_id="../../x")
    assert code(exc) == "validation"
    assert ok["state"] in ("succeeded", "completed", "running", "queued") or ok["exit_code"] in (0, None)
    with pytest.raises(SDKError) as exc:
        repo.sandbox_run([sys.executable, "-c", "raise SystemExit(3)"], driver="local", timeout_secs=60)
    assert code(exc) == "validation" and "failed" in str(exc.value)
    with pytest.raises(SDKError) as exc:
        repo.sandbox_run(["x"], driver="no-such-driver")
    assert code(exc) == "validation"
    with pytest.raises(SDKError) as exc:
        repo.sandbox_status("job", driver="no-such-driver")
    assert code(exc) == "validation"
    status = repo.sandbox_status(ok["job_id"], driver="local")
    assert status["job_id"] == ok["job_id"]

    import av_cli.sandbox.manifest as manifest_mod

    monkeypatch.setattr(manifest_mod, "verify_spec_against_manifest", lambda spec, manifest: (False, "network not allowed"))
    with pytest.raises(SDKError) as exc:
        repo.sandbox_run(["x"], driver="local", improver_id="imp-1")
    assert "Tool manifest violation: network not allowed" in str(exc.value)


def test_canary_run_reports_checks_against_head_metrics(env):
    repo, client, root = env
    suite = {"kind": "canary_suite", "checks": [
        {"name": "loss", "metric": "val_loss", "op": "<", "threshold": 0.5},
        {"name": "acc", "metric": "acc", "op": ">", "threshold": 0.9},
        {"metric": "missing", "threshold": 1},
    ]}
    object_id = casobj.write_object(root, suite)
    import av_areas.evaluation.command.canary as canary

    registry = root / ".av" / "canaries.json"
    registry.write_text(json.dumps({"smoke": object_id}))
    assert canary.load_registry(root).get("smoke") == object_id
    with pytest.raises(SDKError) as exc:
        repo.canary_run("nope")
    assert "Unknown canary suite" in str(exc.value)

    (root / "a.txt").write_text("1")
    assert CliRunner().invoke(cli, ["add", "a.txt"]).exit_code == 0
    assert CliRunner().invoke(cli, ["commit", "-m", "m", "--no-upload", "--metric", "val_loss=0.3", "--metric", "acc=0.5"]).exit_code == 0
    client.session.on("post", "/api/canary-results", 201, {})
    result = repo.canary_run("smoke", improver_id="imp-1")
    by_name = {c["name"]: c["passed"] for c in result["checks"]}
    assert by_name["loss"] is True and by_name["acc"] is False and result["passed"] is False
    assert result["reported"] is True and result["improver_id"] == "imp-1"
    client.available = False
    assert repo.canary_run("smoke", improver_id="imp-1")["reported"] is False
    casobj.object_path(root, object_id).unlink()
    with pytest.raises(SDKError) as exc:
        repo.canary_run("smoke")
    assert "missing locally" in str(exc.value)


@pytest.mark.parametrize("name,args,kwargs,route", [
    ("freeze_set", (True,), {"reason": "r"}, ("post", "/api/freeze/proj")),
    ("eval_freeze", ("s",), {}, ("post", "/api/eval/suites/s/freeze")),
    ("blackboard_post", ("claim",), {}, ("post", "/api/blackboard")),
    ("blackboard_resolve", ("e1",), {}, ("post", "/api/blackboard/e1/resolve")),
    ("strategy_add", ("t", "o"), {}, ("post", "/api/strategy")),
    ("lineage_link", ("c", "r", "m"), {}, ("post", "/api/causal-links")),
    ("search_runs", ("loss",), {}, ("get", "/api/search/runs")),
])
def test_wrappers_map_rejections_to_validation(env, name, args, kwargs, route):
    repo, client, root = env
    client.session.on(route[0], route[1], 500, {"detail": "boom"})
    with pytest.raises(SDKError) as exc:
        getattr(repo, name)(*args, **kwargs)
    assert code(exc) == "validation"


def test_freeze_set_scope_denied_and_lessons_flows(env):
    repo, client, root = env
    client.session.on("post", "/api/freeze/proj", 403, {})
    with pytest.raises(SDKError) as exc:
        repo.freeze_set(False)
    assert code(exc) == "scope_denied" and "unfreeze" in str(exc.value)
    assert repo.lessons_show() is None
    client.session.on("get", "/api/lessons/latest", 200, {"object_id": "ab" * 32})
    shown = repo.lessons_show(project_id="other")
    assert shown["document"] is None and shown["object_id"] == "ab" * 32
    client.downloads["ab" * 32] = json.dumps({"kind": "lessons"}).encode()
    assert repo.lessons_show()["object_id"] == "ab" * 32
