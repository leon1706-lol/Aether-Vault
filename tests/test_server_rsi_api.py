# ruff: noqa: F811
"""Live-server tests for the RSI control-plane routes (eval, tasks, plans, budgets, reviews, sandbox, ...)."""
import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_server import client, db, scoped_users, server_module  # noqa: E402,F401,F811

P = "proj-rsi"


def upload(db, text: str) -> str:
    body = text.encode()
    h = hashlib.sha256(body).hexdigest()
    assert db.post(f"/api/objects/{h}", content=body).status_code in (200, 201)
    return h


# ---- eval -----------------------------------------------------------------------

def test_eval_suite_lifecycle_and_scoring(db):
    obj = upload(db, "suite-a")
    assert db.post("/api/eval/suites", json={"id": "s1", "object_id": obj}).status_code == 422
    assert db.post("/api/eval/suites", json={"project_id": P, "object_id": "zz"}).status_code == 422
    assert db.post("/api/eval/suites", json={"project_id": P, "object_id": "0" * 64}).status_code == 422
    made = db.post("/api/eval/suites", json={"id": "s1", "project_id": P, "object_id": obj, "name": "n", "blind": True})
    assert made.status_code == 200 and made.json() == {"status": "created", "id": "s1"}
    assert db.post("/api/eval/suites", json={"id": "s1", "project_id": P, "object_id": obj}).json()["status"] == "exists"
    listed = db.get("/api/eval/suites", params={"project_id": P}).json()
    assert listed["total"] == 1 and listed["suites"][0]["blind"] is True
    assert db.get("/api/eval/suites/s1").json()["name"] == "n"
    assert db.get("/api/eval/suites/missing").status_code == 404

    other = upload(db, "suite-b")
    assert db.put("/api/eval/suites/missing", json={}).status_code == 404
    assert db.put("/api/eval/suites/s1", json={"object_id": "bad"}).status_code == 422
    assert db.put("/api/eval/suites/s1", json={"object_id": "1" * 64}).status_code == 422
    upd = db.put("/api/eval/suites/s1", json={"object_id": other, "name": "m", "blind": False}).json()
    assert upd["object_id"] == other and upd["name"] == "m" and upd["blind"] is False

    assert db.post("/api/eval/results", json={"project_id": P}).status_code == 422
    assert db.post("/api/eval/results", json={"project_id": P, "suite_id": "nope"}).status_code == 422
    scored = db.post("/api/eval/results", json={"project_id": P, "suite_id": "s1", "run_id": "r1", "score": 0.9, "details": {"a": 1}}).json()
    assert scored["status"] == "recorded" and scored["revealed"] is True
    results = db.get("/api/eval/results", params={"project_id": P, "suite_id": "s1", "run_id": "r1"}).json()
    assert results["total"] == 1 and results["eval_results"][0]["score"] == 0.9
    assert db.post("/api/eval/results/999999/reveal").status_code == 404
    assert db.post(f"/api/eval/results/{scored['id']}/reveal").json()["revealed"] is True

    frozen = db.post("/api/eval/suites/s1/freeze").json()
    assert frozen["frozen"] is True
    assert db.put("/api/eval/suites/s1", json={"name": "x"}).status_code == 409
    assert db.post("/api/eval/suites/missing/freeze").status_code == 404


def test_blind_results_are_redacted_for_non_scorers(db):
    obj = upload(db, "blind-suite")
    db.post("/api/eval/suites", json={"id": "sb", "project_id": P, "object_id": obj, "blind": True})
    db.post("/api/eval/results", json={"project_id": P, "suite_id": "sb", "score": 0.5})
    from types import SimpleNamespace

    hidden = server_module._eval_result_to_dict(SimpleNamespace(id=1, project_id=P, suite_id="sb", run_id=None, revealed=False,
                                                                score=0.5, details=None, scored_by="x", created_at=None), redact=True)
    assert hidden["score"] is None and hidden["revealed"] is False
    full = db.get("/api/eval/results", params={"project_id": P}).json()["eval_results"][0]
    assert full["revealed"] is False and full["score"] == 0.5


def test_eval_adapters(db):
    assert db.post("/api/eval/adapters", json={"project_id": P}).status_code == 422
    for bad in (None, [], [1], "x"):
        assert db.post("/api/eval/adapters", json={"project_id": P, "name": "a", "command": bad}).status_code == 422
    ok = db.post("/api/eval/adapters", json={"id": "ad1", "project_id": P, "name": "a", "command": ["echo", "x"]})
    assert ok.json() == {"status": "created", "id": "ad1"}
    assert db.post("/api/eval/adapters", json={"id": "ad1", "project_id": P, "name": "a", "command": ["echo"]}).json()["status"] == "exists"
    assert db.get("/api/eval/adapters", params={"project_id": P}).json()["adapters"][0]["command"] == ["echo", "x"]
    assert len(db.get("/api/eval/adapters").json()["adapters"]) == 1


# ---- tasks, plans ----------------------------------------------------------------

def test_tasks(db):
    assert db.post("/api/tasks", json={"project_id": P}).status_code == 422
    assert db.post("/api/tasks", json={"id": "t1", "project_id": P, "title": "T", "difficulty": "hard"}).json()["status"] == "created"
    assert db.post("/api/tasks", json={"id": "t1", "project_id": P, "title": "T"}).json()["status"] == "exists"
    assert db.get("/api/tasks", params={"project_id": P, "status": "proposed"}).json()["tasks"][0]["id"] == "t1"
    assert db.get("/api/tasks").json()["tasks"][0]["difficulty"] == "hard"
    assert db.post("/api/tasks/t1/status", json={"status": "bogus"}).status_code == 422
    assert db.post("/api/tasks/none/status", json={"status": "accepted"}).status_code == 404
    assert db.post("/api/tasks/t1/status", json={"status": "accepted"}).json()["status"] == "accepted"


def test_plans(db):
    assert db.post("/api/plans", json={}).status_code == 422
    obj = upload(db, "plan")
    assert db.post("/api/plans", json={"project_id": P, "object_id": "0" * 64}).status_code == 422
    assert db.post("/api/plans", json={"id": "p1", "project_id": P, "object_id": obj}).json()["status"] == "created"
    assert db.post("/api/plans", json={"id": "p1", "project_id": P, "object_id": obj}).json()["status"] == "exists"
    assert db.get("/api/plans/p1").json()["object_id"] == obj
    assert db.get("/api/plans/none").status_code == 404
    assert len(db.get("/api/plans", params={"project_id": P}).json()["plans"]) == 1


# ---- budgets, runs, scheduler ----------------------------------------------------

def test_budgets_consume_until_exhausted(db):
    assert db.post("/api/budgets", json={"project_id": P, "scope": "bad", "scope_ref": "r"}).status_code == 422
    made = db.post("/api/budgets", json={"id": "b1", "project_id": P, "scope": "run", "scope_ref": "r1", "step_limit": 5, "compute_seconds_limit": 10})
    assert made.json()["status"] == "created"
    assert db.post("/api/budgets", json={"id": "b1", "project_id": P, "scope": "run", "scope_ref": "r1"}).json()["status"] == "exists"
    assert db.get("/api/budgets/b1").json()["step_limit"] == 5
    assert db.get("/api/budgets/none").status_code == 404
    assert db.get("/api/budgets", params={"project_id": P, "scope_ref": "r1"}).json()["budgets"][0]["id"] == "b1"
    assert db.post("/api/budgets/none/consume", json={}).status_code == 404
    first = db.post("/api/budgets/b1/consume", json={"steps": 2, "compute_seconds": 1.5, "storage_bytes": 7}).json()
    assert first["exhausted"] is False and first["steps_used"] == 2 and first["storage_bytes_used"] == 7
    last = db.post("/api/budgets/b1/consume", json={"steps": 4}).json()
    assert last["exhausted"] is True and "steps" in str(last["exceeded_dims"])


def test_run_stop_and_scheduler_queue(db):
    assert db.post("/api/runs/none/stop", json={}).status_code == 404
    assert db.post("/api/runs", json={"id": "run-q", "project_id": P}).status_code in (200, 201)
    queue = db.get("/api/scheduler/queue", params={"project_id": P}).json()["queue"]
    assert [r["id"] for r in queue] == ["run-q"]
    assert db.post("/api/runs/run-q/stop", json={"reason": "budget"}).json() == {"status": "stopped", "id": "run-q", "stop_reason": "budget"}
    assert db.get("/api/scheduler/queue").json()["queue"] == []


# ---- causal links, strategy, lessons ---------------------------------------------

def test_causal_links(db):
    assert db.post("/api/causal-links", json={"project_id": P, "cause_type": "x", "cause_ref": "c", "effect_metric": "m"}).status_code == 422
    made = db.post("/api/causal-links", json={"project_id": P, "cause_type": "commit", "cause_ref": "abc", "effect_metric": "loss", "effect_delta": -0.1, "verified": True})
    assert made.json()["status"] == "created"
    rows = db.get("/api/causal-links", params={"project_id": P, "cause_ref": "abc"}).json()["causal_links"]
    assert rows[0]["verified"] is True and rows[0]["effect_delta"] == -0.1


def test_strategy_search(db):
    assert db.post("/api/strategy", json={"project_id": P, "technique": "t", "outcome": "meh"}).status_code == 422
    for tech, out in (("lora", "worked"), ("sgd", "failed")):
        assert db.post("/api/strategy", json={"project_id": P, "technique": tech, "outcome": out, "run_ids": ["r"]}).json()["status"] == "created"
    assert len(db.get("/api/strategy", params={"project_id": P}).json()["entries"]) == 2
    assert [e["technique"] for e in db.get("/api/strategy", params={"technique": "lora"}).json()["entries"]] == ["lora"]
    assert [e["technique"] for e in db.get("/api/strategy", params={"outcome": "failed"}).json()["entries"]] == ["sgd"]
    assert [e["technique"] for e in db.get("/api/strategy", params={"q": "LOR"}).json()["entries"]] == ["lora"]


def test_lessons(db):
    assert db.post("/api/lessons", json={}).status_code == 422
    assert db.post("/api/lessons", json={"project_id": P, "object_id": "0" * 64}).status_code == 422
    obj = upload(db, "lessons")
    assert db.get("/api/lessons/latest", params={"project_id": P}).status_code == 404
    assert db.post("/api/lessons", json={"id": "l1", "project_id": P, "object_id": obj}).json()["id"] == "l1"
    assert db.get("/api/lessons/latest", params={"project_id": P}).json()["id"] == "l1"
    assert db.get("/api/lessons/l1").json()["object_id"] == obj
    assert db.get("/api/lessons/none").status_code == 404


# ---- reviews, critiques, blackboard ----------------------------------------------

def _improver(db, name):
    obj = upload(db, f"manifest-{name}")
    assert db.post("/api/improvers", json={"id": name, "project_id": P, "manifest_object_id": obj}).status_code in (200, 201)
    return name


def test_reviews_and_critiques(db, monkeypatch):
    imp = _improver(db, "imp-1")
    assert db.post("/api/reviews", json={"decision": "meh", "target_id": imp, "target_type": "improver"}).status_code == 422
    assert db.post("/api/reviews", json={"decision": "approve", "target_type": "improver"}).status_code == 422
    assert db.post("/api/reviews", json={"decision": "approve", "target_id": "x", "target_type": "other"}).status_code == 422
    assert db.post("/api/reviews", json={"decision": "approve", "target_id": "x", "target_type": "improver"}).status_code == 404
    assert db.post("/api/reviews", json={"decision": "approve", "target_id": "x", "target_type": "change_set"}).status_code == 404
    ok = db.post("/api/reviews", json={"decision": "approve", "target_id": imp, "target_type": "improver", "comment": "ok"}).json()
    assert ok["decision"] == "approve"
    listed = db.get("/api/reviews", params={"target_type": "improver", "target_id": imp}).json()["reviews"]
    assert listed[0]["comment"] == "ok"

    cs_obj = upload(db, "change-set")
    assert db.post("/api/change-sets", json={"id": "cs1", "project_id": P, "object_id": cs_obj}).status_code in (200, 201)
    assert db.post("/api/reviews", json={"decision": "reject", "target_id": "cs1", "target_type": "change_set"}).json()["decision"] == "reject"

    monkeypatch.setattr(server_module, "_identity", lambda request: "alice")
    db.post("/api/improvers", json={"id": "mine", "project_id": P, "manifest_object_id": cs_obj})
    assert db.post("/api/reviews", json={"decision": "approve", "target_id": "mine", "target_type": "improver"}).status_code == 422
    monkeypatch.undo()

    assert db.post("/api/critiques", json={"target_type": "improver", "target_id": imp}).status_code == 422
    made = db.post("/api/critiques", json={"target_type": "improver", "target_id": imp, "objection": "weak"}).json()
    cid = made["id"]
    assert db.get("/api/critiques", params={"target_type": "improver", "target_id": imp, "status": "open"}).json()["critiques"][0]["id"] == cid
    assert db.post("/api/critiques/none/resolve").status_code == 404
    assert db.post(f"/api/critiques/{cid}/resolve", json={"resolution": "fixed"}).json()["status"] == "resolved"
    assert db.post(f"/api/critiques/{cid}/waive").status_code == 409
    other = db.post("/api/critiques", json={"target_type": "change_set", "target_id": "cs1", "objection": "x"}).json()["id"]
    assert db.post(f"/api/critiques/{other}/waive", json={"resolution": "accepted risk"}).json()["status"] == "waived"


def test_blackboard(db):
    assert db.post("/api/blackboard", json={"project_id": P}).status_code == 422
    entry = db.post("/api/blackboard", json={"project_id": P, "claim": "lr 1e-4 is stable", "evidence": ["run-1"]}).json()["id"]
    assert db.get("/api/blackboard", params={"project_id": P, "status": "open"}).json()["entries"][0]["evidence"] == ["run-1"]
    assert db.post("/api/blackboard/none/resolve").status_code == 404
    assert db.post(f"/api/blackboard/{entry}/resolve").json()["status"] == "resolved"
    assert db.get("/api/blackboard", params={"status": "open"}).json()["entries"] == []


# ---- search ----------------------------------------------------------------------

def test_search_runs_by_metric_delta(db):
    assert db.get("/api/search/runs").status_code == 422
    assert db.get("/api/search/runs", params={"metric": "acc", "direction": "sideways"}).status_code == 422
    assert db.post("/api/runs", json={"id": "parent", "project_id": P}).status_code in (200, 201)
    assert db.post("/api/runs", json={"id": "child", "project_id": P, "parent_run_id": "parent"}).status_code in (200, 201)
    assert db.post("/api/runs", json={"id": "orphan", "project_id": P, "parent_run_id": "ghost"}).status_code in (200, 201)
    assert db.post("/api/runs", json={"id": "plain", "project_id": P}).status_code in (200, 201)
    for rid, val in (("parent", 0.5), ("child", 0.7), ("orphan", 0.9), ("plain", 0.1)):
        done = db.post(f"/api/runs/{rid}/complete", json={"metrics_summary": {"acc": val}})
        assert done.status_code in (200, 201), done.text
    up = db.get("/api/search/runs", params={"project_id": P, "metric": "acc", "min_delta": 0.1}).json()["matches"]
    assert [m["run_id"] for m in up] == ["child"] and round(up[0]["delta"], 2) == 0.2
    assert db.get("/api/search/runs", params={"metric": "acc", "direction": "down"}).json()["matches"] == []
    assert db.get("/api/search/runs", params={"metric": "acc", "limit": 1}).json()["matches"][0]["run_id"] == "child"


# ---- sandbox, tool manifests, action logs ----------------------------------------

def test_sandbox_jobs(db):
    assert db.post("/api/sandbox/jobs", json={"id": "j1", "project_id": P, "driver": "nope"}).status_code == 422
    made = db.post("/api/sandbox/jobs", json={"id": "j1", "project_id": P, "driver": "local", "command": ["x"], "improver_id": "i"})
    assert made.json()["status"] == "created"
    assert db.post("/api/sandbox/jobs", json={"id": "j1", "project_id": P, "driver": "docker"}).json()["status"] == "exists"
    assert db.post("/api/sandbox/jobs/none/status", json={"state": "running"}).status_code == 404
    assert db.post("/api/sandbox/jobs/j1/status", json={"state": "weird"}).status_code == 422
    assert db.post("/api/sandbox/jobs/j1/status", json={"state": "running"}).json()["state"] == "running"
    done = db.post("/api/sandbox/jobs/j1/status", json={"state": "succeeded", "exit_code": 0}).json()
    assert done["state"] == "succeeded" and done["exit_code"] == 0
    assert db.get("/api/sandbox/jobs/j1").json()["command"] == ["x"]
    assert db.get("/api/sandbox/jobs/none").status_code == 404
    assert db.get("/api/sandbox/jobs", params={"project_id": P, "state": "succeeded"}).json()["jobs"][0]["id"] == "j1"
    assert db.post("/api/sandbox/jobs/none/cancel").status_code == 404
    assert db.post("/api/sandbox/jobs/j1/cancel").json()["state"] == "cancelled"


def test_tool_manifests(db):
    assert db.post("/api/tool-manifests", json={"project_id": P}).status_code == 422
    assert db.post("/api/tool-manifests", json={"project_id": P, "improver_id": "i", "object_id": "0" * 64}).status_code == 422
    obj = upload(db, "tools")
    assert db.get("/api/tool-manifests/latest", params={"project_id": P, "improver_id": "i"}).status_code == 404
    assert db.post("/api/tool-manifests", json={"id": "m1", "project_id": P, "improver_id": "i", "object_id": obj}).json()["id"] == "m1"
    assert db.get("/api/tool-manifests/latest", params={"project_id": P, "improver_id": "i"}).json()["id"] == "m1"
    assert db.get("/api/tool-manifests/m1").json()["object_id"] == obj
    assert db.get("/api/tool-manifests/none").status_code == 404


def test_action_logs(db):
    assert db.post("/api/action-logs", json={}).status_code == 422
    assert db.post("/api/action-logs", json={"project_id": P, "object_id": "0" * 64}).status_code == 422
    obj = upload(db, "actions")
    assert db.post("/api/action-logs", json={"id": "a1", "project_id": P, "run_id": "r1", "object_id": obj}).json()["id"] == "a1"
    assert db.get("/api/action-logs/a1").json()["run_id"] == "r1"
    assert db.get("/api/action-logs/none").status_code == 404
    assert db.get("/api/action-logs", params={"project_id": P, "run_id": "r1"}).json()["action_logs"][0]["id"] == "a1"


# ---- server-side improver promotion gate ---------------------------------------------

def _publish_pack(db, improver_policies):
    import json

    obj = upload(db, json.dumps({"improver_policies": improver_policies}))
    assert db.post("/api/policy-packs", json={"project_id": P, "object_id": obj}).status_code in (200, 201)


def test_promotion_without_a_published_policy_is_allowed_and_recorded(db):
    imp = _improver(db, "imp-open")
    assert db.post("/api/improvers/nope/promote", json={}).status_code == 404
    assert db.post(f"/api/improvers/{imp}/promote", json={"into_branch": "../x"}).status_code == 422
    done = db.post(f"/api/improvers/{imp}/promote", json={"into_branch": "main"}).json()
    assert done["allowed"] and done["policy_pack_id"] is None and done["event_id"]
    current = db.get("/api/improver-promotions", params={"project_id": P}).json()
    assert current["current"]["improver_id"] == imp and len(current["history"]) == 1
    assert db.get("/api/improver-promotions", params={"project_id": P, "into_branch": "other"}).json()["current"] is None


def test_the_published_pack_arms_the_dual_gate_server_side(db):
    imp = _improver(db, "imp-gated")
    _publish_pack(db, {"main": {"require_canaries": True, "require_review": True}})

    def promote(**extra):
        return db.post(f"/api/improvers/{imp}/promote", json={"into_branch": "main", **extra}).json()

    denied = promote()
    assert not denied["allowed"] and denied["rule"] == "require_canaries" and denied["policy_pack_id"]
    suite = upload(db, "canary-suite")
    db.post("/api/canary-results", json={"project_id": P, "improver_id": imp, "suite_object_id": suite, "passed": False})
    assert promote()["rule"] == "require_canaries"
    db.post("/api/canary-results", json={"project_id": P, "improver_id": imp, "suite_object_id": suite, "passed": True})
    assert promote()["rule"] == "require_review"
    db.post("/api/reviews", json={"decision": "approve", "target_id": imp, "target_type": "improver"})
    critique = db.post("/api/critiques", json={"target_id": imp, "target_type": "improver", "objection": "flaky"}).json()
    assert promote()["rule"] == "require_review" and "open critique" in promote()["reason"]
    db.post(f"/api/critiques/{critique['id']}/resolve", json={"resolution": "fixed"})

    before = len(db.get("/api/improver-promotions", params={"project_id": P}).json()["history"])
    preview = promote(dry_run=True)
    assert preview["allowed"] and preview["dry_run"] and preview["event_id"] is None
    assert len(db.get("/api/improver-promotions", params={"project_id": P}).json()["history"]) == before
    final = promote()
    assert final["allowed"] and final["rule"] is None
    assert db.get("/api/improver-promotions", params={"project_id": P}).json()["current"]["improver_id"] == imp


def test_force_bypasses_the_pack_only_with_the_admin_scope_and_a_freeze_blocks_everything(db):
    imp = _improver(db, "imp-force")
    _publish_pack(db, {"main": {"require_canaries": True}})
    forced = db.post(f"/api/improvers/{imp}/promote", json={"into_branch": "main", "force": True}).json()
    assert forced["allowed"] and forced["rule"] == "force"
    assert db.post(f"/api/freeze/{P}", json={"frozen": True, "reason": "incident"}).status_code == 200
    blocked = db.post(f"/api/improvers/{imp}/promote", json={"into_branch": "main", "force": True}).json()
    assert not blocked["allowed"] and blocked["rule"] == "frozen" and "incident" in blocked["reason"]


# ---- eval vault: scoring needs the scorer scope --------------------------------------

def test_a_trainer_token_without_the_scorer_scope_cannot_score_or_reveal(db, scoped_users):
    reader = {"Authorization": "Bearer reader-token-12345"}
    body_bytes = b"vault-suite"
    obj = hashlib.sha256(body_bytes).hexdigest()
    root = {"Authorization": "Bearer root-token-12345"}
    assert db.post(f"/api/objects/{obj}", content=body_bytes, headers=root).status_code in (200, 201)
    server_module._AUTH_USERS["scorer"] = {"token": "scorer-token-12345", "expires_at": None, "scopes": ["scorer", "eval:write"]}
    scorer = {"Authorization": "Bearer scorer-token-12345"}
    assert db.post("/api/eval/suites", json={"id": "vs", "project_id": P, "object_id": obj, "blind": True}, headers=scorer).status_code == 200
    body = {"project_id": P, "suite_id": "vs", "score": 0.7}
    denied = db.post("/api/eval/results", json=body, headers=reader)
    assert denied.status_code == 403 and denied.json()["detail"] == {"error": "scope_denied", "required_scope": "scorer"}
    recorded = db.post("/api/eval/results", json=body, headers=scorer)
    assert recorded.status_code == 200
    assert db.post(f"/api/eval/results/{recorded.json()['id']}/reveal", headers=reader).status_code == 403
    seen = db.get("/api/eval/results", params={"project_id": P}, headers=reader).json()["eval_results"][0]
    assert seen["score"] is None and seen["revealed"] is False


# ---- budget auto-stop -----------------------------------------------------------------

def test_an_exhausted_budget_stops_its_run_only_when_asked(db):
    assert db.post("/api/runs", json={"id": "run-b", "project_id": P}).status_code in (200, 201)
    db.post("/api/budgets", json={"id": "bs", "project_id": P, "scope": "run", "scope_ref": "run-b", "step_limit": 3})
    plain = db.post("/api/budgets/bs/consume", json={"steps": 9}).json()
    assert plain["exhausted"] and plain["stopped_runs"] == []
    assert [r["id"] for r in db.get("/api/scheduler/queue", params={"project_id": P}).json()["queue"]] == ["run-b"]
    under = db.post("/api/budgets/bs/consume", json={"steps": 0, "auto_stop": True}).json()
    assert under["stopped_runs"] == ["run-b"]
    assert db.get("/api/scheduler/queue", params={"project_id": P}).json()["queue"] == []
    assert db.get("/api/runs/run-b").json()["stop_reason"] == "budget_exhausted: steps"
    assert db.post("/api/budgets/bs/consume", json={"auto_stop": True}).json()["stopped_runs"] == []


def test_a_lineage_budget_stops_the_run_and_its_descendants_but_not_siblings(db):
    for run_id, parent in (("root", None), ("kid", "root"), ("grandkid", "kid"), ("other", None)):
        assert db.post("/api/runs", json={"id": run_id, "project_id": P, "parent_run_id": parent}).status_code in (200, 201)
    db.post("/api/budgets", json={"id": "bl", "project_id": P, "scope": "lineage", "scope_ref": "root", "step_limit": 1})
    stopped = db.post("/api/budgets/bl/consume", json={"steps": 2, "auto_stop": True}).json()["stopped_runs"]
    assert sorted(stopped) == ["grandkid", "kid", "root"]
    assert [r["id"] for r in db.get("/api/scheduler/queue", params={"project_id": P}).json()["queue"]] == ["other"]


# ---- strategy / lessons search --------------------------------------------------------

def test_strategy_search_covers_outcome_hyperparameters_and_escapes_wildcards(db):
    entries = [("lora", "worked", {"lr": "3e-4", "note": "100%_safe"}), ("full-ft", "failed", {"lr": "1e-2"})]
    for technique, outcome, hp in entries:
        assert db.post("/api/strategy", json={"project_id": P, "technique": technique, "outcome": outcome,
                                              "hyperparameters": hp}).status_code in (200, 201)

    def names(q):
        return [e["technique"] for e in db.get("/api/strategy", params={"project_id": P, "q": q}).json()["entries"]]

    assert names("LOR") == ["lora"] and names("failed") == ["full-ft"] and names("3e-4") == ["lora"]
    assert names("100%_safe") == ["lora"] and names("%") == ["lora"] and names("zzz") == []


def test_lessons_search_reads_the_documents(db):
    import json

    for text in ("always warm up the learning rate", "prefer smaller batches"):
        obj = upload(db, json.dumps({"lessons": [text]}))
        assert db.post("/api/lessons", json={"project_id": P, "object_id": obj}).status_code in (200, 201)
    everything = db.get("/api/lessons", params={"project_id": P}).json()["lessons"]
    assert len(everything) == 2
    hit = db.get("/api/lessons", params={"project_id": P, "q": "WARM UP"}).json()["lessons"]
    assert len(hit) == 1 and hit[0]["id"] == everything[1]["id"]
    assert db.get("/api/lessons", params={"project_id": P, "q": "nothing"}).json()["lessons"] == []
    assert len(db.get("/api/lessons", params={"project_id": P, "limit": 1}).json()["lessons"]) == 1


def test_lessons_search_skips_versions_whose_object_cannot_be_read(db, monkeypatch):
    import json

    obj = upload(db, json.dumps({"lessons": ["keep"]}))
    db.post("/api/lessons", json={"project_id": P, "object_id": obj})
    monkeypatch.setattr(server_module.storage, "get_object_path", lambda *a, **k: None)
    assert db.get("/api/lessons", params={"project_id": P, "q": "keep"}).json()["lessons"] == []
    monkeypatch.setattr(server_module.storage, "get_object_path", lambda *a, **k: "no/such/file")
    assert db.get("/api/lessons", params={"project_id": P, "q": "keep"}).json()["lessons"] == []


def test_force_without_the_admin_scope_is_refused(db, monkeypatch):
    imp = _improver(db, "imp-force-denied")
    monkeypatch.setattr(server_module, "_AUTH_USERS", {
        "promoter": {"token": "promoter-token-12345", "expires_at": None, "scopes": ["improver:write"]}})
    headers = {"Authorization": "Bearer promoter-token-12345"}
    denied = db.post(f"/api/improvers/{imp}/promote", json={"force": True}, headers=headers)
    assert denied.status_code == 403 and denied.json()["detail"]["required_scope"] == "admin"
    assert db.post(f"/api/improvers/{imp}/promote", json={}, headers=headers).status_code == 200


def test_require_signature_denies_manifests_that_are_unsigned_unreadable_or_missing(db, monkeypatch):
    imp = _improver(db, "imp-signature")
    _publish_pack(db, {"main": {"require_signature": True}})
    denied = db.post(f"/api/improvers/{imp}/promote", json={"into_branch": "main"}).json()
    assert not denied["allowed"] and denied["rule"] == "require_signature"

    for name, document in (("json-list", "[1, 2]"), ("json-object", '{"a": 1}')):
        obj = upload(db, document)
        assert db.post("/api/improvers", json={"id": f"imp-{name}", "project_id": P, "manifest_object_id": obj}).status_code in (200, 201)
        assert not db.post(f"/api/improvers/imp-{name}/promote", json={"into_branch": "main"}).json()["allowed"]

    real = server_module.storage.get_object_path
    manifest = hashlib.sha256(b"manifest-imp-signature").hexdigest()
    for answer in (None, "Z:/no/such/object"):
        monkeypatch.setattr(server_module.storage, "get_object_path",
                            lambda oid, tenant=None, _a=answer, **k: _a if oid == manifest else real(oid, tenant))
        assert not db.post(f"/api/improvers/{imp}/promote", json={"into_branch": "main"}).json()["allowed"]
