"""Tags: immutable names for commits. The engine writes and syncs them (`av_engine.tags_sync`)."""
from __future__ import annotations

from av_core.errors import AVError
from av_engine.callsite import repository
from av_engine.repo import configured_remote, load_config

from .. import contracts


def create(request: contracts.CreateTag, context) -> dict:
    """`waiting` is set when the tag is queued although the repository has a remote; without one it simply goes out
    with the first push."""
    from av_engine.tags_sync import TagProtected, create_tag

    root = repository(context)
    try:
        data = create_tag(root, request.name, request.rev, request.message, request.force)
    except TagProtected as exc:
        raise AVError("policy_denied", exc.message) from None
    if data["queued"] and configured_remote(load_config(root)) is not None:
        context.extra.get("waiting", lambda: None)()
    return data


def listing(request: contracts.ListTags, context) -> dict:
    from av_engine.tags_sync import list_tags

    return {"tags": list_tags(repository(context), request.pattern)}


def delete(request: contracts.OneName, context) -> dict:
    from av_engine.tags_sync import delete_tag

    return delete_tag(repository(context), request.name)


def signature_status(body: dict | None) -> str:
    if not body or not isinstance(body.get("signature"), dict):
        return "unsigned"
    from av_core.signing import SigningUnavailable, verify_signature

    try:
        ok, reason = verify_signature({**body})
    except SigningUnavailable:
        return "unverifiable"
    return "verified" if ok else f"invalid: {reason}"


def show(request: contracts.OneName, context) -> dict:
    """`context.extra["body"]`, when given, gets the annotation itself."""
    from av_engine import refs
    from av_engine.handoff import load_commit

    root = repository(context)
    info = refs.read_tag(root, request.name)
    if not info:
        raise AVError("validation", f"no tag named '{request.name}'")
    commit = load_commit(root, info["target"]) or {}
    body = info["tag"]
    if body:
        context.extra.get("body", lambda found: None)(body)
    return {"name": request.name, "target": info["target"], "annotated": info["annotated"], "object": info["object"],
            "tagger": (body or {}).get("tagger"), "time": (body or {}).get("time"),
            "message": (body or {}).get("message"), "signature": signature_status(body),
            "commit": {"message": commit.get("message"), "author": commit.get("author"),
                       "timestamp": commit.get("timestamp")}}
