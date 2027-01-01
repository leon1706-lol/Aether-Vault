# ruff: noqa: F811
"""AV-10 / AV-11: the registry recomputes a pushed commit's hash, tells a duplicate from a conflict, and bounds its input."""
import hashlib
import sys
import threading
import uuid
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_server import client, db, server_module  # noqa: E402,F401,F811

from python.av_core.signing import canonical_commit_bytes  # noqa: E402

HEX = "a" * 64


def hashed(**fields):
    """A commit payload hashed the way `_finalize_commit` hashes it: over everything but the hash and signature."""
    payload = {"parents": [], "author": "tester", "timestamp": "2026-12-18T10:00:00+00:00", "message": "m",
               "tree": {}, "tags": [], "metrics": {}, "project_id": f"p-{uuid.uuid4().hex[:6]}", "project_name": "p"}
    payload.update(fields)
    return {**payload, "hash": hashlib.sha256(canonical_commit_bytes(payload)).hexdigest()}


def test_server_accepts_correctly_hashed_commit(db, strict_commit_hash):
    commit = hashed(tree={"a/b.txt": {"hash": HEX, "size": 3, "type": "code"}}, metrics={"loss": 0.25}, tags=["x"])
    assert db.post("/api/commits", json=commit).status_code == 201


def test_server_rejects_commit_with_wrong_hash(db, strict_commit_hash):
    commit = {**hashed(), "hash": "b" * 64}
    resp = db.post("/api/commits", json=commit)
    assert resp.status_code == 422 and resp.json()["detail"]["error"] == "commit_hash_mismatch"
    assert db.get(f"/api/commits/{'b' * 64}").status_code == 404


def test_server_rejects_a_payload_changed_after_hashing(db, strict_commit_hash):
    commit = hashed(message="original")
    commit["message"] = "changed after hashing"
    assert db.post("/api/commits", json=commit).status_code == 422


def test_duplicate_identical_commit_is_idempotent(db, strict_commit_hash):
    commit = hashed()
    assert db.post("/api/commits", json=commit).status_code == 201
    again = db.post("/api/commits", json=commit)
    assert again.status_code == 409 and again.text == "Commit already exists"


def test_duplicate_hash_with_different_payload_is_conflict(db, monkeypatch):
    monkeypatch.setattr(server_module, "VERIFY_COMMIT_HASH", False)  # only way two payloads can share one hash
    first = hashed(message="one")
    assert db.post("/api/commits", json=first).status_code == 201
    other = {**first, "message": "a different commit under the same hash"}
    resp = db.post("/api/commits", json=other)
    assert resp.status_code == 409 and resp.json() == {"error": "commit_conflict", "hash": first["hash"]}


def test_restore_header_skips_the_recomputation(db, strict_commit_hash):
    commit = {**hashed(), "hash": "c" * 64}
    assert db.post("/api/commits", json=commit, headers={"X-AV-Restore": "1"}).status_code == 201


def test_concurrent_identical_commit_pushes_are_idempotent(db, strict_commit_hash):
    commit = hashed(tree={"f.txt": {"hash": HEX, "size": 1, "type": "code"}})
    codes = []

    def push():
        codes.append(db.post("/api/commits", json=commit).status_code)

    threads = [threading.Thread(target=push) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(codes).count(201) == 1 and set(codes) <= {201, 409}, codes


class _Resp:
    def __init__(self, status, body=None, text=""):
        self.status_code, self._body, self.text = status, body, text

    def json(self):
        if self._body is None:
            raise ValueError("not json")
        return self._body


@pytest.mark.parametrize("resp,expected", [
    (_Resp(201), True),
    (_Resp(409, text="Commit already exists"), True),
    (_Resp(409, {"error": "commit_conflict"}), False),
    (_Resp(422, text="refused"), False),
    (_Resp(500), False),
])
def test_client_does_not_treat_conflicting_duplicate_as_success(resp, expected):
    from python.av_engine.client import VaultClient

    client_ = VaultClient("http://registry.invalid", None)
    client_.session = type("S", (), {"post": staticmethod(lambda *a, **k: resp)})()
    assert client_.push_commit({"hash": HEX}) is expected


# ---- AV-11: bounds ----------------------------------------------------------------------------------------------------

def rejected(db, **fields):
    resp = db.post("/api/commits", json=hashed(**fields))
    assert resp.status_code in (400, 413, 422), resp.text
    return resp


def test_commit_rejects_path_over_max_depth(db, strict_commit_hash):
    rejected(db, tree={"/".join(["d"] * 65) + "/f": {"hash": HEX}})


def test_commit_rejects_path_over_max_length(db, strict_commit_hash):
    rejected(db, tree={"/".join(["d" * 200] * 21) + "/f": {"hash": HEX}})
    rejected(db, tree={"x" * 256: {"hash": HEX}})


@pytest.mark.parametrize("tree", [[["a", {"hash": HEX}]], "a", {"code": [], "artifacts": {}}, {"a": 5}, {"a": None}])
def test_commit_rejects_non_string_path_or_non_object_tree(db, strict_commit_hash, tree):
    rejected(db, tree=tree)


@pytest.mark.parametrize("tree", [
    {"../x": {"hash": HEX}}, {"/abs": {"hash": HEX}}, {"a//b": {"hash": HEX}}, {"a\\b": {"hash": HEX}}, {".av/x": {"hash": HEX}},
    {"a": {"hash": "zz"}}, {"a": {}}, {"a": {"hash": HEX, "size": -1}}, {"a": {"hash": HEX, "size": True}},
    {"a": {"hash": HEX, "layers": "no"}}, {"a": {"hash": HEX, "layers": [{"hash": "bad"}]}},
    {"a": {"hash": HEX, "chunks": [{"hash": HEX, "offset": -5}]}}, {"a": {"hash": HEX}, "a/b": {"hash": HEX}},
])
def test_commit_rejects_malformed_tree_entry(db, strict_commit_hash, tree):
    rejected(db, tree=tree)


def test_commit_rejects_oversized_nested_metrics(db, strict_commit_hash):
    deep: dict = {}
    cursor = deep
    for _ in range(40):
        cursor["n"] = {}
        cursor = cursor["n"]
    rejected(db, metrics={"deep": deep})


def test_commit_rejects_payload_over_total_body_limit(db, strict_commit_hash, monkeypatch):
    monkeypatch.setattr(server_module, "MAX_COMMIT_BODY_BYTES", 500)
    resp = db.post("/api/commits", json=hashed(message="x" * 2000))
    assert resp.status_code == 413


def test_tree_builder_handles_maximum_supported_depth(db, strict_commit_hash, monkeypatch):
    monkeypatch.setattr(server_module, "MAX_PATH_DEPTH", 64)
    commit = hashed(tree={"/".join(["d"] * 63) + "/leaf.bin": {"hash": HEX, "size": 1, "type": "artifact"}})
    assert db.post("/api/commits", json=commit).status_code == 201
    assert db.get(f"/api/commits/{commit['hash']}").status_code == 200


def test_very_deep_path_builds_without_recursion_when_the_operator_allows_it(db, strict_commit_hash, monkeypatch):
    monkeypatch.setattr(server_module, "MAX_PATH_DEPTH", 1200)
    monkeypatch.setattr(server_module, "MAX_PATH_LEN", 8000)
    commit = hashed(tree={"/".join(["d"] * 1100) + "/leaf": {"hash": HEX}})
    assert db.post("/api/commits", json=commit).status_code == 201


def test_tree_problem_unit():
    assert server_module.tree_problem({}) is None
    assert server_module.tree_problem({"a": HEX, "b/c": {"hash": HEX, "size": 1, "layers": [{"hash": HEX, "size": 2, "name": "l"}]}}) is None
    assert "too many" in server_module.tree_problem({str(i): HEX for i in range(server_module.MAX_TREE_ENTRIES + 1)})
    assert server_module.json_problem({"a": [1, {"b": 2}]}) is None
    assert server_module.json_problem([[[[[[[[[[1]]]]]]]]]]) == "nested too deeply"
    assert server_module.json_problem(list(range(10)), max_nodes=5) == "too many values"


@pytest.mark.parametrize("tree,why", [
    ("nope", "not an object"),
    ({"a": "z" * 64}, "invalid hash"),
    ({"a": {"hash": HEX, "type": "x" * 40}}, "invalid type"),
    ({"a": {"hash": HEX, "layers": [{"hash": HEX, "size": -1}]}}, "invalid size"),
    ({"a": {"hash": HEX, "layers": [{"hash": HEX, "name": 5}]}}, "invalid name"),
])
def test_tree_problem_names_each_malformed_shape(tree, why):
    assert why in server_module.tree_problem(tree)


def test_parents_must_be_a_list_of_hashes(db):
    for parents in ("x", [5], ["nothex"]):
        resp = db.post("/api/commits", json=hashed(parents=parents))
        assert resp.status_code == 422 and "parents" in resp.text


def test_a_commit_push_without_a_content_length_is_refused(db):
    def body():
        yield b"{}"

    resp = db.post("/api/commits", content=body())
    assert resp.status_code == 411


def test_startup_stops_on_a_database_role_problem(monkeypatch):
    import asyncio

    async def problem():
        return "the database role may bypass row-level security"

    monkeypatch.setattr(server_module, "app_role_problem", problem)
    monkeypatch.setattr(server_module.edition, "check_startup", lambda: None)
    monkeypatch.setattr(server_module, "init_db", lambda: asyncio.sleep(0))

    async def enter():
        async with server_module.lifespan(server_module.app):
            pass

    with pytest.raises(RuntimeError, match="row-level"):
        asyncio.run(enter())
