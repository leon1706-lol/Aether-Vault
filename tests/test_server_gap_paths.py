# ruff: noqa: F811
"""Live-server tests for the CAS fallbacks, change sets, policy packs, canaries and pure helpers of the registry."""
import asyncio
import sys
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_server import client, db, server_module  # noqa: E402,F401,F811
from test_server_gaps import upload, uid  # noqa: E402


def test_parent_and_signature_decoders_tolerate_garbage():
    assert server_module._full_parents("a", "{broken") == ["a"]
    assert server_module._full_parents("a", "5") == ["a"]
    assert server_module._full_parents("a", '["b"]') == ["a", "b"]
    assert server_module._full_parents(None, 12) == []
    assert server_module._signature_out("") is None
    assert server_module._signature_out("[1]") is None
    assert server_module._signature_out("nope") is None
    assert server_module._signature_out('{"k": 1}') == {"k": 1}


def test_tree_helpers_handle_empty_roots_and_evict_the_oldest(db, monkeypatch):
    async def go():
        assert await server_module.resolve_tree(None, "") == {}
        monkeypatch.setattr(server_module, "_TREE_CACHE_MAX", 2)
        server_module._tree_cache.clear()
        for h in ("a" * 64, "b" * 64, "c" * 64):
            assert await server_module._resolve_tree_cached(_NoDb(), h) == {}
        assert list(server_module._tree_cache) == ["b" * 64, "c" * 64]

    class _NoDb:
        async def execute(self, stmt):
            class R:
                def scalars(self):
                    class S:
                        def all(self_inner):
                            return []
                    return S()
            return R()

    asyncio.run(go())


def test_commit_and_ref_fall_back_to_the_legacy_file_store(db, monkeypatch):
    commit = "e" * 64
    monkeypatch.setattr(server_module.storage, "get_commit", lambda h: {"hash": h, "legacy": True})
    assert db.get(f"/api/commits/{commit}").json()["legacy"] is True
    monkeypatch.setattr(server_module.storage, "get_ref", lambda name: "f" * 64)
    ref = db.get("/api/refs/legacy-ref").json()
    assert ref["commit_hash"] == "f" * 64


def test_stats_use_database_aggregates_once_objects_exist(db):
    upload(db, "stats-object")
    stats = db.get("/api/stats").json()
    assert stats["total_objects"] >= 1 and "total_commits" in stats


def test_change_sets_exist_filter_and_validate(db):
    obj, project, cs = upload(db, "cs-object"), uid("p"), uid("cs")
    body = {"id": cs, "project_id": project, "object_id": obj}
    assert db.post("/api/change-sets", json={"object_id": obj}).status_code == 422
    assert db.post("/api/change-sets", json=body).status_code == 200
    assert db.post("/api/change-sets", json=body).json()["status"] == "exists"
    rows = db.get("/api/change-sets", params={"project_id": project, "status": "proposed",
                                              "improver_id": "none"}).json()
    assert rows["total"] == 0


def test_policy_packs_chain_lookup_and_validation(db):
    obj, project = upload(db, "pack-object"), uid("p")
    pid = uid("pack")
    assert db.post("/api/policy-packs", json={"object_id": obj}).status_code == 422
    assert db.get("/api/policy-packs/latest", params={"project_id": project}).status_code == 404
    first = db.post("/api/policy-packs", json={"id": pid, "project_id": project, "object_id": obj})
    assert first.status_code == 200
    assert db.post("/api/policy-packs", json={"id": pid, "project_id": project, "object_id": obj}).json()["status"] == "exists"
    assert db.post("/api/policy-packs", json={"project_id": project, "object_id": obj, "prev_id": "ghost"}).status_code == 422
    assert db.get("/api/policy-packs", params={"project_id": project}).json()["total"] == 1
    assert db.get("/api/policy-packs/latest", params={"project_id": project}).json()["id"] == pid
    assert db.get(f"/api/policy-packs/{pid}").json()["id"] == pid
    assert db.get("/api/policy-packs/ghost").status_code == 404


def test_canary_results_require_identity_fields(db):
    obj = upload(db, "canary-suite")
    assert db.post("/api/canary-results", json={"suite_object_id": obj}).status_code == 422


def test_webhook_url_and_replay_validation(db):
    assert db.post("/api/webhooks", json={"url": "ftp://x", "secret": "s"}).status_code == 422
    assert db.post("/api/admin/webhook-deliveries/999999999/replay").status_code == 404


def test_run_lineage_rejects_bad_depth_and_unknown_cursor(db):
    rid = uid("r")
    db.post("/api/runs", json={"id": rid, "project_id": uid("p")})
    assert db.get(f"/api/runs/{rid}/lineage", params={"depth": 0}).status_code == 422
    assert db.get(f"/api/runs/{rid}/lineage", params={"cursor": "ghost"}).status_code == 422
    assert db.get(f"/api/runs/{rid}/lineage", params={"cursor": rid}).status_code == 200
    assert db.get("/api/improvers/none/lineage").status_code == 404
