"""Turns a finished run into the manifest and the signed certificate."""
from __future__ import annotations

import datetime
import json
from pathlib import Path
from typing import Any

from av_core._version import version as av_version
from av_plugin_sdk import __version__ as sdk_version

from . import certificate, verifier
from .manifest import Manifest
from .state import State


def make_manifest(repo_root: Path, state: State, items: list[dict[str, Any]]) -> Manifest:
    mapping = state.done_revisions()
    made = Manifest()
    made.extend("files", ({k: i[k] for k in ("revision", "path", "state", "sha256", "size")} for i in items))
    for source_id, commit_hash, commit in verifier.commits(repo_root, mapping):
        made.add("revisions", {"source": source_id, "commit": commit_hash, "parents": commit.get("parents", [])})
        made.add("metadata", {"source": source_id, "author": commit.get("author", ""),
                              "time": commit.get("imported_from", {}).get("time", ""),
                              "message": commit.get("message", ""), "metrics": commit.get("metrics", {})})
    made.extend("references", ({"source": name, "ref": ref} for name, ref in sorted(state.get("refs", {}).items())))
    made.extend("links", state.get("meaning", {}).get("links", []))
    for source_id, _, commit in verifier.commits(repo_root, mapping):
        named = commit.get("imported_from", {}).get("extra", {}).get("source_commit")
        if named:
            made.add("links", {"kind": "made-from", "from": source_id, "to": named, "commit": mapping.get(named, "")})
    return made


def certify(repo_root: Path, state: State, *, signer: str, fallback: verifier.Reader | None = None) -> dict[str, Any]:
    """Checks the result a second time and writes `manifest.json` and `certificate.json`."""
    plan, items = state.plan(), state.items()
    mapping = state.done_revisions()
    verify = plan["options"]["verify"]
    result: dict[str, Any] = {"checked": 0, "total": sum(bool(i["transferred"]) for i in items), "problems": [], "how": "not checked"}
    if verify != "none":
        gone = set(state.get("superseded", []))  # a bucket's earlier states cannot be read again
        result = verifier.check(repo_root, mapping, [i for i in items if i["revision"] not in gone],
                                plan["source"]["platform"], plan["source"]["location"], fallback)
    made = make_manifest(repo_root, state, items)
    open_points = [{"item": i["path"], "reason": f"{i['state']}: {i['reason']}"}
                   for i in items if i["state"] in ("failed", "partial")] + result["problems"]
    exceptions = [{"item": i["path"], "reason": i["reason"]} for i in items if i["state"] in ("unsupported", "converted", "referenced")]
    if result["how"] == verifier.SAME_INTERFACE:
        exceptions.append({"reason": "checked against the same interface as the copy"})
    if verify != "full":
        exceptions.append({"reason": f"verification was set to {verify}"})
    moved = sum(bool(i["transferred"]) for i in items) + sum(i["state"] == "referenced" for i in items)
    meant = state.get("meaning", {"total": 0, "problems": []})
    open_points += meant["problems"]
    facts = {
        "state": state.status, "source": {"platform": plan["source"]["platform"], "address": plan["source"]["location"],
                                          "version": plan["source"]["version"], "revisions": plan["revisions"]},
        "target": {"commits": len(mapping), "refs": {m["ref"]: m["new"] for m in state.get("moves", [])}},
        "plan_hash": plan["hash"],
        "options": {**plan["options"], "on_secret": state.get("on_secret", "stop")}, "approvals": [signer],
        "versions": {"av": av_version, "adapter": plan["adapter"]["version"], "sdk": sdk_version},
        "times": {"finished": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")},
        "conversions": {"secrets blanked": sum(i["state"] == "converted" for i in items)},
        "hash_methods": ["sha256"], "checked_how": result["how"], "open": open_points, "exceptions": exceptions,
        "transfer": {"done": moved, "total": len(items) - sum(i["state"] == "unsupported" for i in items)},
        "verification": {"done": result["checked"], "total": result["total"]},
        # a file that is byte for byte the source's means the same; runs are rewritten, so each is compared
        "meaning": {"done": moved + meant["total"] - len(meant["problems"]), "total": moved + meant["total"]},
    }
    document = certificate.build(facts, made, signer=signer)
    state.write_json("manifest.json", made.record())
    state.write_json("certificate.json", document)
    return document


def load_manifest(state: State) -> Manifest:
    return Manifest.from_record(json.loads((state.folder / "manifest.json").read_text(encoding="utf-8")))
