"""The report: every item in exactly one state, with moved, checked and converted counted apart."""
from __future__ import annotations

from typing import Any

import html as _html

from av_engine import objstore
from av_plugin_sdk.types import STATES

from ..rules.health import health, percent
from .state import State

FORMAT = "migration-report/1.0"
TITLES = {"preserved": "fully preserved", "converted": "converted", "partial": "partially preserved",
          "referenced": "referenced, not copied", "unsupported": "unsupported", "failed": "failed"}


def _personal(state: State) -> dict[str, Any]:
    """Files that may hold personal data, and how often each kind was seen. It is a hint; it cannot find everything."""
    found = state.get("personal", {})
    kinds: dict[str, int] = {}
    for per_file in found.values():
        for kind, count in per_file.items():
            kinds[kind] = kinds.get(kind, 0) + count
    return {"files": len(found), "kinds": kinds, "paths": sorted(found)[:200]}


def _links(state: State) -> dict[str, Any]:
    """Runs and the commits they belong to, and how much was stored once although several files held it."""
    done = state.done_revisions()
    found = state.get("links", {"links": [], "unlinked": 0})
    copied = [i for i in state.items() if i["transferred"] and i["sha256"]]
    distinct = {i["sha256"]: i["size"] or 0 for i in copied}
    return {"runs": [{**link, "commit": done.get(link["run"], ""), "of": done.get(link["source_commit"], "")}
                     for link in found["links"]],
            "unlinked_runs": found["unlinked"], "saved_bytes": sum(i["size"] or 0 for i in copied) - sum(distinct.values())}


def _savings(state: State) -> dict[str, int]:
    """Bytes that did not have to be copied or stored: unchanged since the revision before, the same content in several
    places, and what compression made smaller."""
    copied = [i for i in state.items() if i["transferred"] and i["sha256"]]
    distinct = {i["sha256"]: i["size"] or 0 for i in copied}
    smaller = 0
    for digest, size in distinct.items():
        stored = objstore.object_file(state.repo_root, digest)
        if stored.is_file():  # a file kept in pieces has no object of its own and is not counted
            smaller += max(size - stored.stat().st_size, 0)
    return {"unchanged_bytes": state.total("unchanged:"),
            "duplicate_bytes": sum(i["size"] or 0 for i in copied) - sum(distinct.values()), "compressed_bytes": smaller}


def build(state: State) -> dict[str, Any]:
    plan, items = state.plan(), state.items()
    verify = plan["options"]["verify"]
    open_items = [{"path": i["path"], "revision": i["revision"], "state": i["state"], "reason": i["reason"]}
                  for i in items if i["state"] in ("failed", "partial", "unsupported")]
    counts = {name: sum(i["state"] == name for i in items) for name in STATES}
    transferred, verified = (sum(bool(i[key]) for i in items) for key in ("transferred", "verified"))
    meaning = state.get("meaning", {"total": 0, "problems": []})
    parts = {
        "completeness": (counts["preserved"] + counts["converted"] + counts["referenced"], len(items)),
        "verification": (verified if verify != "none" else 0, transferred),
        "meaning": (meaning["total"] - len(meaning["problems"]), meaning["total"]),
        "dependencies": (len(items) - counts["referenced"], len(items)),
    }
    unsettled = (len(open_items) + counts["referenced"] + len(meaning["problems"]) + len(state.get("findings", []))
                 + (transferred - verified if verify != "none" else 1))
    return {
        "health": {"score": health(list(parts.values()), unsettled), "open": unsettled,
                   "parts": {name: percent(*part) for name, part in parts.items()}},
        "meaning": meaning,
        "format": FORMAT, "id": state.id, "state": state.status, "plan": plan["hash"], "source": plan["source"],
        "verify": verify, "checked": verify != "none",
        "counts": counts, "transferred": transferred, "verified": verified,
        "converted": sum(bool(i["converted"]) for i in items), "items": len(items),
        "bytes": sum(i["size"] or 0 for i in items if i["transferred"]),
        "commits": len(state.done_revisions()), "refs": state.get("refs", {}),
        "warnings": plan["warnings"] + state.get("warnings", []), "open": open_items,
        "secrets": state.get("findings", []), "personal": _personal(state), "links": _links(state),
        "savings": _savings(state),
    }


def markdown(report: dict[str, Any]) -> str:
    lines = [f"# Migration {report['id']}", ""]
    if not report["checked"]:
        lines += ["**Not verified.** The copy was not compared with the source.", ""]
    score = report["health"]
    lines += [f"**Health: {score['score']} of 100** ({score['open']} open points): "
              + ", ".join(f"{name} {value}%" for name, value in score["parts"].items()) + ".", ""]
    lines += [f"State: {report['state']}. Source: {report['source']['platform']} at `{report['source']['location']}`.",
              "", "| Result | Items |", "|---|---|"]
    lines += [f"| {TITLES[name]} | {report['counts'][name]} |" for name in STATES]
    lines += ["", f"Transferred: {report['transferred']}. Verified: {report['verified']}. Converted: {report['converted']}.",
              f"Commits: {report['commits']}. Bytes copied: {report['bytes']}."]
    if report["refs"]:
        lines += ["", "## Branches and tags", ""] + [f"- `{ref}` from `{name}`" for name, ref in sorted(report["refs"].items())]
    if report["state"] == "finalised":
        lines += ["", "The downloaded working files were deleted. That does not overwrite the disk."]
    if report["open"]:
        lines += ["", "## Open points", ""] + [f"- {o['state']}: `{o['path']}` ({o['reason']})" for o in report["open"][:200]]
    if report["meaning"]["problems"]:
        lines += ["", "## Runs that differ from the source", ""] + [
            f"- `{p['item']}`: {p['reason']}" for p in report["meaning"]["problems"][:200]]
    if report["links"]["runs"] or report["links"]["unlinked_runs"]:
        lines += ["", "## Runs and commits", "",
                  f"- {len(report['links']['runs'])} run(s) linked to the commit they name",
                  f"- {report['links']['unlinked_runs']} run(s) name no commit that is here, and are not linked"]
    if report["links"]["saved_bytes"]:
        lines += ["", f"{report['links']['saved_bytes']} bytes were in more than one place and are stored once."]
    saved = report["savings"]
    if any(saved.values()):
        lines += ["", f"Saved: {saved['unchanged_bytes']} bytes unchanged between revisions and not copied again, "
                      f"{saved['duplicate_bytes']} bytes held twice and stored once, "
                      f"{saved['compressed_bytes']} bytes by compression."]
    if report["personal"]["files"]:
        lines += ["", "## Possible personal data (a hint; it cannot find everything)", ""] + [
            f"- {kind}: {count}" for kind, count in sorted(report["personal"]["kinds"].items())]
        lines += [f"- in `{path}`" for path in report["personal"]["paths"][:20]]
    if report["secrets"]:
        lines += ["", "## Secrets found: the run waits for a decision", ""] + [
            f"- `{f['path']}` line {f['line']}: {f['kind']}" for f in report["secrets"][:200]]
    if report["warnings"]:
        lines += ["", "## Warnings", ""] + [f"- {w['message']} {w.get('item', '')}".rstrip() for w in report["warnings"][:200]]
    return "\n".join(lines) + "\n"


def html(report: dict[str, Any]) -> str:
    """The same report as one page without scripts."""
    rows = "".join(f"<tr><th>{_html.escape(TITLES[n])}</th><td>{report['counts'][n]}</td></tr>" for n in STATES)
    return ("<!doctype html><meta charset=\"utf-8\"><title>Migration " + _html.escape(report["id"]) + "</title>"
            "<style>body{font:15px sans-serif;max-width:60em;margin:2em auto}th{text-align:left;padding-right:1em}"
            "pre{white-space:pre-wrap}</style>"
            f"<table>{rows}</table><pre>{_html.escape(markdown(report))}</pre>\n")
