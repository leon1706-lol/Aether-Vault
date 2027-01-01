"""The agent's context memory: notes that only grow, and the `.avh` document built from them."""
from __future__ import annotations

import datetime
import json
import os
from pathlib import Path

from av_core.errors import AVError
from av_engine.callsite import repository
from av_engine.commitpath import resolve_run_id
from av_engine.handoff import _context_notes, build_handoff_dict, upgrade_handoff, validate_handoff

from .. import contracts


def note(request: contracts.Note, context) -> dict:
    root = repository(context)
    path = root / ".av" / "context" / "memory.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    # the active run is stamped at write time, so a later search can be limited to it
    entry = {"ts": datetime.datetime.now(datetime.timezone.utc).isoformat(),
             "agent": request.agent or os.environ.get("AV_AUTHOR", "anonymous"), "note": request.note,
             "run_id": resolve_run_id(root)}
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry) + "\n")
    return {"appended": True, "entry": entry}


def notes(request: contracts.Nothing, context) -> dict:
    return {"notes": _context_notes(repository(context))}


def search(request: contracts.SearchNotes, context) -> dict:
    """A plain substring match: the run and the time narrow first, then the query filters what is left."""
    found = _context_notes(repository(context))
    if request.run_id:
        found = [n for n in found if n.get("run_id") == request.run_id]
    if request.since:
        found = [n for n in found if (n.get("ts") or "") >= request.since]
    needle = request.query if request.case_sensitive else request.query.lower()
    matches = []
    for entry in found:
        text = entry.get("note") or ""
        if needle in (text if request.case_sensitive else text.lower()):
            matches.append(entry)
    return {"query": request.query, "matches": matches, "count": len(matches)}


def validate(request: contracts.Nothing, context) -> dict:
    path = repository(context) / "handoff.avh"
    if not path.exists():
        raise AVError("validation", "handoff.avh not found — run `av handoff` first.")
    problems = validate_handoff(upgrade_handoff(json.loads(path.read_text(encoding="utf-8"))))
    return {"valid": not problems, "problems": problems}


def _previous(root: Path, against: str | None) -> dict | None:
    if against:
        path = Path(against)
        if not path.exists():
            raise AVError("validation", f"File not found: {against}")
        return upgrade_handoff(json.loads(path.read_text(encoding="utf-8")))
    snapshots = sorted((root / "Aether-Handoff" / "snapshots").glob("*.avh"))
    if not snapshots:
        return None
    try:
        return upgrade_handoff(json.loads(snapshots[-1].read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError):
        return None


def compare(request: contracts.CompareHandoff, context) -> dict:
    """What changed between the current document and an earlier one: notes, metrics, files, the replay recipe."""
    root = repository(context)
    current = upgrade_handoff(build_handoff_dict(root, None))
    previous = _previous(root, request.against) or {}

    def note_texts(document):
        return [n.get("note") for n in (document.get("context_memory") or {}).get("notes", [])]

    result: dict = {"against": request.against or "(latest snapshot)"}
    before = note_texts(previous)
    result["notes_added"] = [text for text in note_texts(current) if text not in before]
    old, new = previous.get("metrics") or {}, current.get("metrics") or {}
    result["metrics_changed"] = {k: {"from": old.get(k), "to": new.get(k)}
                                 for k in set(old) | set(new) if old.get(k) != new.get(k)}
    summary = current.get("semantic_summary")
    result["semantic_summary_changed"] = bool(previous.get("semantic_summary") != summary)
    if isinstance(summary, dict):
        files = summary.get("files") or {}
        for kind in ("added", "removed", "changed"):
            result[f"files_{kind}"] = len(files.get(kind, []))
    result["replay_changed"] = bool(previous and previous.get("replay") != current.get("replay"))
    return result


def _markdown(document: dict) -> str:
    lines = [f"# Aether-Vault Context — {document.get('current_branch', '?')}",
             f"- commit: `{document.get('current_commit_hash')}`"]
    pointer = (document.get("lineage") or {}).get("code_pointer") or {}
    lines.append(f"- code: `{pointer.get('git_remote','?')}@{str(pointer.get('git_sha'))[:10]}` "
                 f"dirty={pointer.get('dirty')}")
    if document.get("semantic_summary"):
        lines.append(f"- changes: {document['semantic_summary'].get('summary')}")
    memory = document.get("context_memory") or {}
    trend = memory.get("metrics_history_tail") or []
    if trend:
        lines.append("\n## Metric trend\n")
        lines += [f"- `{e['hash']}` {e['message']} → {e['metrics']}" for e in trend]
    remembered = memory.get("notes") or []
    if remembered:
        lines.append("\n## Agent memory\n")
        lines += [f"- [{(n.get('ts') or '')[:19]}] {n.get('agent','?')}: {n.get('note')}" for n in remembered]
    return "\n".join(lines)


def export(request: contracts.ExportContext, context) -> dict:
    document = build_handoff_dict(repository(context), None)
    # checked on this read too, so a bug in the builder shows here as loudly as in `av handoff`
    problems = validate_handoff(document)
    if problems:
        raise AVError("validation", "The freshly built .avh document failed validation (this is a bug in "
                                    "build_handoff_dict, not your input) — " + "; ".join(problems))
    if request.format == "avh":
        rendered = json.dumps(document, indent=2)
    elif request.format == "json":
        rendered = json.dumps(document["context_memory"], indent=2)
    else:
        rendered = _markdown(document)
    if not request.out:
        return {"format": request.format, "document": rendered}
    Path(request.out).write_text(rendered if rendered.endswith("\n") else rendered + "\n", encoding="utf-8")
    return {"written": request.out, "format": request.format}
