"""The registry's garbage collection keeps every object a database row names, not only what commits reach."""
from __future__ import annotations

import asyncio
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from test_server import _make_commit, _upload_object, client, db, server_module  # noqa: E402

# The server's own modules: test_server loads it as `python.av_server`.
FIXTURES = (client, db)  # imported for pytest
gc_roots = server_module.gc_run.gc_roots
own_storage = gc_roots.own_storage


def _document(db, name: str, **more) -> str:
    return _upload_object(db, json.dumps({"kind": name, **more}, sort_keys=True).encode())


def _created(db, path: str, body: dict) -> None:
    resp = db.post(path, json=body)
    assert resp.status_code in (200, 201), f"{path}: {resp.text}"


def test_collection_keeps_every_object_a_record_names(db, monkeypatch):
    monkeypatch.setattr(server_module, "GC_GRACE_SECONDS", 0)
    project = "gc-roots"
    names = ("improver", "change_set", "policy_pack", "canary_suite", "eval_suite", "plan", "lessons",
             "tool_manifest", "action_log", "handoff", "env_snapshot")
    kept = {name: _document(db, name) for name in names}

    _created(db, "/api/improvers", {"project_id": project, "manifest_object_id": kept["improver"]})
    _created(db, "/api/change-sets", {"project_id": project, "object_id": kept["change_set"], "risk": "low"})
    _created(db, "/api/policy-packs", {"project_id": project, "object_id": kept["policy_pack"]})
    _created(db, "/api/canary-results", {"project_id": project, "improver_id": "imp-1",
                                         "suite_object_id": kept["canary_suite"], "passed": True})
    _created(db, "/api/eval/suites", {"project_id": project, "object_id": kept["eval_suite"], "name": "suite"})
    _created(db, "/api/plans", {"project_id": project, "object_id": kept["plan"]})
    _created(db, "/api/lessons", {"project_id": project, "object_id": kept["lessons"]})
    _created(db, "/api/tool-manifests", {"project_id": project, "improver_id": "imp-1",
                                         "object_id": kept["tool_manifest"]})
    _created(db, "/api/action-logs", {"project_id": project, "object_id": kept["action_log"]})
    _created(db, "/api/runs", {"id": "gc-run", "project_id": project, "name": "gc"})
    _created(db, "/api/runs/gc-run/avh", {"avh_object_id": kept["handoff"]})
    _created(db, "/api/commits", _make_commit("gc-env", env_snapshot_id=kept["env_snapshot"], project_id=project))
    orphan = _document(db, "orphan")

    resp = db.post("/api/admin/gc")
    assert resp.status_code == 200, resp.text

    gone = [name for name, oid in kept.items() if db.get(f"/api/objects/{oid}").status_code != 200]
    assert gone == []
    assert db.get(f"/api/objects/{orphan}").status_code == 404


def test_collection_follows_the_ids_a_kept_document_names(db, monkeypatch):
    monkeypatch.setattr(server_module, "GC_GRACE_SECONDS", 0)
    weights = _upload_object(db, b"weights named by a manifest" * 100)
    inner = _document(db, "inner", file=weights)
    manifest = _document(db, "improver_manifest", code=[{"path": "a.py", "hash": inner}])
    _created(db, "/api/improvers", {"project_id": "gc-follow", "manifest_object_id": manifest})

    assert db.post("/api/admin/gc").status_code == 200

    for oid in (manifest, inner, weights):
        assert db.get(f"/api/objects/{oid}").status_code == 200


def test_a_new_column_that_names_an_object_must_be_listed():
    listed = {(model.__tablename__, name) for model, name in gc_roots.ROOTS} | set(gc_roots.NOT_OBJECTS)
    named = {(table.name, column.name) for table in gc_roots.DBRun.metadata.sorted_tables for column in table.columns
             if column.name.endswith(("object_id", "snapshot_id"))}
    assert named == listed


class _Rows:
    def __init__(self, value):
        self.value = value

    def scalar_one_or_none(self):
        return self.value


class _Db:
    def __init__(self, size):
        self.size = size

    async def execute(self, _statement):
        return _Rows(self.size)


class _NoDisk:
    def get_object_path(self, _object_id, _scope):
        return None


def _bucket(monkeypatch, *, there: bool, content: bytes | None):
    async def backend_of(_db, _tenant, _sha):
        return object() if there else None

    async def read_bytes(_db, _tenant, _sha):
        return content

    monkeypatch.setattr(own_storage, "backend_of", backend_of)
    monkeypatch.setattr(own_storage, "read_bytes", read_bytes)


def _read(db_, storage, object_id):
    return asyncio.run(gc_roots._document(db_, storage, "t1", None, object_id))


def test_a_document_is_read_from_the_workspace_bucket_too(monkeypatch):
    oid = "a" * 64
    _bucket(monkeypatch, there=True, content=b'{"x": 1}')
    assert _read(_Db(8), _NoDisk(), oid) == b'{"x": 1}'
    assert _read(_Db(gc_roots._MAX_DOCUMENT + 1), _NoDisk(), oid) == b""
    assert _read(_Db(8), _NoDisk(), "not-an-id") == b""
    _bucket(monkeypatch, there=False, content=None)
    assert _read(_Db(8), _NoDisk(), oid) == b""


def test_a_big_or_damaged_file_on_disk(tmp_path, monkeypatch):
    monkeypatch.setattr(gc_roots, "_MAX_DOCUMENT", 10)
    big = tmp_path / "big"
    big.write_bytes(b"{" * 11)
    assert gc_roots._read_small(big) == b""
    assert gc_roots._read_small(tmp_path / "missing") is None


def test_an_unreadable_document_keeps_every_object_of_its_workspace(db, monkeypatch):
    monkeypatch.setattr(server_module, "GC_GRACE_SECONDS", 0)
    manifest = _document(db, "manifest")
    other = _upload_object(db, b"an object only the unreadable document might name")
    _created(db, "/api/improvers", {"project_id": "gc-unread", "manifest_object_id": manifest})
    monkeypatch.setattr(gc_roots, "_read_small", lambda _path: None)

    assert db.post("/api/admin/gc").status_code == 200

    for oid in (manifest, other, hashlib.sha256(b"an object only the unreadable document might name").hexdigest()):
        assert db.get(f"/api/objects/{oid}").status_code == 200
