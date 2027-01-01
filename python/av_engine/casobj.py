"""casobj.py — content-addressed CAS objects for non-file RSI artifacts (v1.3.1).
Canonical sorted-keys JSON -> sha256 id -> a CAS object under `.av/objects/<hh>/<rest>`,
referenced by id from a commit payload or another object. Every RSI artifact (improver
manifest, change set, policy pack, eval suite, plan, budget, lessons object, tool
manifest, action log) uses this same shape.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

from av_core.canonical import DEFAULT_EXCLUDE, canonical_bytes, object_id  # noqa: F401 - offered here since 1.3
from av_core.signing import sign_object as sign_object  # offered here since 1.3
from av_core.signing import verify_object as verify_object

def object_path(repo_root: Path, oid: str) -> Path:
    return repo_root / ".av" / "objects" / oid[:2] / oid[2:]


def write_object(repo_root: Path, doc: dict, exclude: tuple = ()) -> str:
    """Writes `doc` to the CAS and returns its id. An existing file under that id is kept only
    if its bytes still hash to it; a damaged one is replaced."""
    data = canonical_bytes(doc, exclude=exclude)
    oid = hashlib.sha256(data).hexdigest()
    path = object_path(repo_root, oid)
    if path.exists():
        try:
            if hashlib.sha256(path.read_bytes()).hexdigest() == oid:
                return oid
        except OSError:
            pass
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".tmp{os.getpid()}")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    return oid


def read_object(repo_root: Path, oid: str) -> dict | None:
    """The document stored under `oid`, or None if it is absent, malformed, or its bytes no
    longer hash to `oid` (callers treat None as "fetch it again"). Local objects written before
    signatures became part of the id are still accepted when they match the old rule."""
    path = object_path(repo_root, oid)
    try:
        from av_core import codec as objcodec

        data = b"".join(objcodec.iter_object(path))
        doc = json.loads(data.decode("utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(doc, dict):
        return None
    if hashlib.sha256(data).hexdigest() == oid:
        return doc
    if "signature" in doc and hashlib.sha256(canonical_bytes(doc, exclude=DEFAULT_EXCLUDE)).hexdigest() == oid:
        return doc
    return None
