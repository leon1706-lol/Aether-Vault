"""The repository's signing keys, commit signatures and attestation tags: tamper evidence, not a trust network."""
from __future__ import annotations

import datetime
import hashlib
import hmac as hmac_mod
import json

from av_core import signing as keys
from av_core.errors import AVError
from av_engine.callsite import repository
from av_engine.repo import load_config

from .. import contracts


def _commit(repo_root, commit_hash: str) -> dict:
    from av_engine.handoff import load_commit

    commit = load_commit(repo_root, commit_hash)
    if not commit:
        raise AVError("validation", f"Unknown commit: {commit_hash}")
    return commit


def keygen(request: contracts.Nothing, context) -> dict:
    repo_root = repository(context)
    try:
        priv, pub = keys.generate_keypair(repo_root)
    except keys.SigningUnavailable as exc:
        raise AVError("validation", str(exc)) from exc
    except FileExistsError as exc:
        raise AVError("validation", "Signing keys already exist in .av/keys/ — delete them first to rotate.") from exc
    return {"configured": True, "algo": "ed25519", "private_key": str(priv), "public_key": str(pub)}


def listing(request: contracts.Nothing, context) -> dict:
    return {"keys": keys.list_keys(repository(context))}


def fingerprint(request: contracts.Nothing, context) -> dict:
    pub_path = keys.public_key_path(repository(context))
    if not pub_path.exists():
        raise AVError("validation", "No signing key — run `av registry keygen` first.")
    return {"fingerprint": keys.fingerprint(pub_path.read_bytes())}


def rotate(request: contracts.Nothing, context) -> dict:
    """`context.extra["confirm"](old_fingerprint)`, when given, may stop the rotation."""
    repo_root = repository(context)
    pub_path = keys.public_key_path(repo_root)
    old = keys.fingerprint(pub_path.read_bytes()) if pub_path.exists() else None
    confirm = context.extra.get("confirm")
    if confirm and not confirm(old):
        return {"aborted": True}
    try:
        priv, pub = keys.rotate_keypair(repo_root)
    except FileNotFoundError as exc:
        raise AVError("validation", str(exc)) from exc
    return {"archived_fingerprint": old, "new_fingerprint": keys.fingerprint(pub.read_bytes()),
            "private_key": str(priv), "public_key": str(pub)}


def export_signature(request: contracts.ExportSignature, context) -> dict:
    """The signature of one commit as a record that can be checked without this repository."""
    commit = _commit(repository(context), request.commit_hash)
    try:
        blob = keys.export_signature_blob(request.commit_hash, commit)
    except ValueError as exc:
        raise AVError("validation", str(exc)) from exc
    if not request.out_path:
        return blob
    with open(request.out_path, "w", encoding="utf-8") as f:
        f.write(json.dumps(blob, indent=2, sort_keys=True) + "\n")
    return {**blob, "path": request.out_path}


def attest(request: contracts.OneCommit, context) -> dict:
    repo_root = repository(context)
    key = load_config(repo_root).get("attest_key")
    if not key:
        raise AVError("validation", "No attestation key — run `av registry keygen` first.")
    _commit(repo_root, request.commit_hash)
    sig = hmac_mod.new(key.encode(), request.commit_hash.encode(), hashlib.sha256).hexdigest()
    result = invoke_mergeless_attest_tag(repo_root, [f"attest:{sig[:16]}"])
    return {"commit": request.commit_hash, "signature": sig, "applied_via_new_commit": result}


def invoke_mergeless_attest_tag(repo_root, tags):
    """Records the attestation as a zero-content metadata commit (audit-friendly)."""
    from av_engine.commitpath import commit_staged
    from av_engine.index import Index

    idx = Index(repo_root)
    if not idx.get_staged_entries():
        # nothing staged: create a marker file so the metadata commit has content
        marker = repo_root / ".av" / "attestations.log"
        with open(marker, "a", encoding="utf-8") as f:
            f.write(json.dumps({"tagged_at": datetime.datetime.now(
                datetime.timezone.utc).isoformat(), "tags": tags}) + "\n")
    return commit_staged(repo_root, "attestation record", tags=tuple(tags), defer_upload=True)


def verify(request: contracts.VerifyCommit, context) -> dict:
    """The commit's signature, else a detached record, else a legacy attestation tag; unsigned is not a failure.
    `context.extra["note"]` receives what to say about an imported commit."""
    repo_root = repository(context)
    commit = _commit(repo_root, request.commit_hash)
    if request.signature_file:
        with open(request.signature_file, "r", encoding="utf-8") as f:
            detached = json.load(f)
        try:
            ok, reason = keys.verify_detached(commit, detached)
        except keys.SigningUnavailable as exc:
            raise AVError("validation", str(exc)) from exc
        return {"verified": ok, "reason": reason, "scheme": "ed25519-detached",
                "detached_fingerprint": detached.get("fingerprint")}
    if isinstance(commit.get("signature"), dict):
        return _embedded(repo_root, commit, context)
    key = load_config(repo_root).get("attest_key")
    if not key:
        return {"verified": False, "reason": "unsigned", "scheme": None}
    expected = hmac_mod.new(key.encode(), commit["hash"].encode(), hashlib.sha256).hexdigest()
    match = any(t == f"attest:{expected[:16]}" for t in commit.get("tags") or [])
    return {"verified": match, "scheme": "hmac-attest", "signature_prefix": expected[:16]}


def _embedded(repo_root, commit: dict, context) -> dict:
    try:
        ok, reason = keys.verify_signature(commit)
    except keys.SigningUnavailable as exc:
        raise AVError("validation", str(exc)) from exc
    local_key = keys.load_public_key_hex(repo_root)
    data = {"verified": ok, "reason": reason, "scheme": "ed25519",
            "signed_with_this_repos_key": bool(local_key) and commit["signature"].get("public_key") == local_key,
            "signature_prefix": str(commit["signature"].get("sig", ""))[:16]}
    imported = commit.get("imported_from")
    if isinstance(imported, dict):
        data["imported_from"] = str(imported.get("platform", ""))
        data["signed_by"] = "importer"
        say = context.extra.get("note")
        if say:
            say(f"Imported from {data['imported_from']}; signed by whoever imported it, "
                f"not by the original author {commit.get('author', '')}.")
    return data
