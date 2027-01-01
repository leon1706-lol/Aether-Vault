"""The one canonical form of a stored document: its bytes, and so its id and what is signed."""
from __future__ import annotations

import hashlib
import json

DEFAULT_EXCLUDE = ("signature",)


def canonical_bytes(doc: dict, exclude: tuple = DEFAULT_EXCLUDE) -> bytes:
    """Sorted-keys JSON of `doc` minus `exclude` — the one canonicalization rule every
    CAS object (and, via `signing.canonical_commit_bytes`, every commit) shares."""
    canon = {k: v for k, v in doc.items() if k not in exclude}
    return json.dumps(canon, sort_keys=True).encode("utf-8")


def object_id(doc: dict, exclude: tuple = ()) -> str:
    """Content-addressed id: sha256 of the stored bytes, so the id the registry checks an upload
    against is the id the object was written under. The signature is part of those bytes;
    `verify_object` still checks it over the signature-less canonical form."""
    return hashlib.sha256(canonical_bytes(doc, exclude=exclude)).hexdigest()
