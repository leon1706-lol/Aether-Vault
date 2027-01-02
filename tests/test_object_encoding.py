# ruff: noqa: F811
"""The registry accepts avz1 uploads, verifies the decoded bytes' hash, and bounds what they may expand to."""
import hashlib
import io
import os
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_server import client, db, server_module  # noqa: E402,F401,F811

from av_core import codec as objcodec  # noqa: E402

HEADERS = {"X-AV-Object-Encoding": "avz1"}


def raw_bytes(n=300_000):
    rng = random.Random(os.urandom(4))
    return b"".join(bytes((rng.choice((0x3C, 0x3D)), rng.randrange(256))) for _ in range(n // 2))


def encoded(raw: bytes) -> bytes:
    out = io.BytesIO()
    objcodec.encode_stream(io.BytesIO(raw), len(raw), out, 2)
    return out.getvalue()


def test_health_advertises_the_encoding(db):
    assert db.get("/api/health").json()["object_encodings"] == ["avz1"]


def test_encoded_upload_is_stored_raw_and_downloads_as_the_original(db):
    raw = raw_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    body = encoded(raw)
    assert len(body) < len(raw)
    assert db.post(f"/api/objects/{digest}", content=body, headers=HEADERS).status_code == 201
    assert db.get(f"/api/objects/{digest}").content == raw


def test_encoded_upload_with_the_wrong_hash_is_refused_and_leaves_nothing(db):
    raw = raw_bytes()
    wrong = hashlib.sha256(b"other").hexdigest()
    resp = db.post(f"/api/objects/{wrong}", content=encoded(raw), headers=HEADERS)
    assert resp.status_code == 400 and db.head(f"/api/objects/{wrong}").status_code == 404
    assert not list(server_module.storage.objects_dir.glob("**/*.tmp.*"))


def test_malformed_or_unknown_encodings_are_refused(db):
    raw = raw_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    assert db.post(f"/api/objects/{digest}", content=raw, headers=HEADERS).status_code == 400
    assert db.post(f"/api/objects/{digest}", content=encoded(raw)[:-9], headers=HEADERS).status_code == 400
    assert db.post(f"/api/objects/{digest}", content=raw, headers={"X-AV-Object-Encoding": "gzip"}).status_code == 415
    assert db.head(f"/api/objects/{digest}").status_code == 404


def test_a_small_upload_cannot_declare_a_decoded_size_above_the_limit(db, monkeypatch):
    monkeypatch.setattr(server_module, "MAX_UPLOAD_BYTES", 100_000)
    zeros = bytes(1_000_000)
    digest = hashlib.sha256(zeros).hexdigest()
    body = encoded(zeros)
    assert len(body) < 100_000
    resp = db.post(f"/api/objects/{digest}", content=body, headers=HEADERS)
    assert resp.status_code == 413 and db.head(f"/api/objects/{digest}").status_code == 404


def test_the_encoded_body_itself_is_limited_while_streaming(db, monkeypatch):
    monkeypatch.setattr(server_module, "MAX_UPLOAD_BYTES", 1000)
    raw = os.urandom(5000)
    digest = hashlib.sha256(raw).hexdigest()
    out = io.BytesIO()
    objcodec.wrap_stored(io.BytesIO(raw), len(raw), out)
    assert db.post(f"/api/objects/{digest}", content=out.getvalue(), headers=HEADERS).status_code == 413


def test_a_compressed_body_that_fits_the_plan_is_refused_when_its_decoded_size_does_not(db, monkeypatch):
    async def quota(request, session):
        return "tenant", 10_000

    async def used(session, tenant):
        return 0

    monkeypatch.setattr(server_module, "_quota_of", quota)
    monkeypatch.setattr(server_module.usage, "used", used)
    zeros = bytes(1_000_000)
    body = encoded(zeros)
    assert len(body) < 10_000
    digest = hashlib.sha256(zeros).hexdigest()
    resp = db.post(f"/api/objects/{digest}", content=body, headers=HEADERS)
    assert resp.status_code in (402, 403, 413) and db.head(f"/api/objects/{digest}").status_code == 404


def test_a_large_encoded_body_is_spooled_in_pieces_and_a_chunked_one_over_the_limit_is_refused(db, monkeypatch):
    raw = os.urandom(5 * 1024 * 1024)
    digest = hashlib.sha256(raw).hexdigest()
    out = io.BytesIO()
    objcodec.wrap_stored(io.BytesIO(raw), len(raw), out)
    body = out.getvalue()
    pieces = (body[i:i + 65536] for i in range(0, len(body), 65536))  # no Content-Length: only the stream limit applies
    assert db.post(f"/api/objects/{digest}", content=pieces, headers=HEADERS).status_code == 201
    assert db.get(f"/api/objects/{digest}").content == raw

    monkeypatch.setattr(server_module, "MAX_UPLOAD_BYTES", 1000)
    other = os.urandom(5000)
    small = io.BytesIO()
    objcodec.wrap_stored(io.BytesIO(other), len(other), small)
    chunked = (small.getvalue()[i:i + 512] for i in range(0, len(small.getvalue()), 512))
    assert db.post(f"/api/objects/{hashlib.sha256(other).hexdigest()}", content=chunked, headers=HEADERS).status_code == 413


def test_decoded_size_counts_against_the_plan_limit(db, monkeypatch):
    async def quota(request, session):
        return "tenant", 10

    async def used(session, tenant):
        return 0

    monkeypatch.setattr(server_module, "_quota_of", quota)
    monkeypatch.setattr(server_module.usage, "used", used)
    zeros = bytes(1_000_000)
    digest = hashlib.sha256(zeros).hexdigest()
    resp = db.post(f"/api/objects/{digest}", content=encoded(zeros), headers=HEADERS)
    assert resp.status_code in (402, 403, 413) and db.head(f"/api/objects/{digest}").status_code == 404


def test_a_range_of_a_compressed_object_is_answered_from_the_middle(db):
    raw = raw_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    assert db.post(f"/api/objects/{digest}", content=encoded(raw), headers=HEADERS).status_code == 201
    stored = server_module.storage.get_object_path(digest, None)
    assert objcodec.compress_file(Path(stored), force=True) in ("compressed", "skipped")
    for header, start, end in (("bytes=100-199", 100, 200), ("bytes=299000-", 299000, len(raw)), ("bytes=0-999999999", 0, len(raw))):
        answer = db.get(f"/api/objects/{digest}", headers={"Range": header})
        assert answer.content == raw[start:end]
        if objcodec.is_encoded(Path(stored)):
            assert answer.status_code == 206 and answer.headers["content-range"] == f"bytes {start}-{end - 1}/{len(raw)}"
