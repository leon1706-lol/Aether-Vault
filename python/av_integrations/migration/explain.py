"""Read-only answers about a plan or a migration: what the result will look like, what collides, what still points at the
old place, and why one file was treated the way it was."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from av_engine.integrity import ref_targets

from ..rules.refnames import flat_names
from . import dependencies as needs
from . import plan as plans
from .engine import source_for
from .state import MigrationError, State

#: files of a project that may name the tool it is moving away from, and what names it
_PLACES = ((".dvc/config", r"url\s*="), (".gitattributes", r"filter=lfs"), (".lfsconfig", r"url\s*="),
           (".github/workflows/*.y*ml", r"dvc |git lfs|mlflow|wandb"), (".gitlab-ci.yml", r"dvc |git lfs|mlflow|wandb"),
           ("*.py", r"^\s*(import|from) (mlflow|wandb|neptune|clearml|comet_ml)\b"),
           ("dvc.yaml", r"stages:"), ("requirements*.txt", r"^(dvc|mlflow|wandb|neptune|clearml|comet[-_]ml)\b"))
_MOST = 2 << 20


def why(state: State, path: str) -> list[dict[str, Any]]:
    """Every time the file appears in the history, what happened to it and why."""
    found = [item for item in state.items() if item["path"] == path]
    if not found:
        raise MigrationError(f"{state.id} holds no file named {path}")
    commits = state.done_revisions()
    return [{"revision": i["revision"], "commit": commits.get(i["revision"], ""), "state": i["state"],
             "reason": i["reason"] or "copied byte for byte", "transferred": bool(i["transferred"]),
             "verified": bool(i["verified"]), "converted": bool(i["converted"]), "size": i["size"],
             "sha256": i["sha256"]} for i in found]


def pending(state: State) -> list[dict[str, str]]:
    """What a `resume` does first, in the words continue, repeat or ask."""
    found, done = [], state.done_revisions()
    for step, subject in state.open_steps():
        if step == "finalise":
            found.append({"what": "continue", "detail": "move the branches and tags and write the record"})
        elif step == "rollback":
            found.append({"what": "continue", "detail": "undo the branches and tags: run `av migrate rollback` again"})
        elif subject not in done:
            found.append({"what": "repeat", "detail": f"copy revision {subject[:12]}"})
    if state.get("findings"):
        found.append({"what": "ask", "detail": "files hold what looks like a secret; choose with --on-secret"})
    failed = sorted({item["path"] for item in state.items() if item["state"] == "failed"})
    if failed:
        found.append({"what": "repeat", "detail": f"{len(failed)} files that failed, the first {failed[0]}"})
    if state.status in ("running", "paused", "incomplete"):
        left = state.plan()["revisions"] - len(done)
        if left > 0:
            found.append({"what": "continue", "detail": f"{len(done)} revisions are done, {left} to go"})
    return found


def diagnostics(state: State) -> dict[str, Any]:
    """Plan, journal and log for a support bundle. Names of files, branches, people and places are replaced."""
    plan, items = state.plan(), state.items()
    names: dict[str, str] = {}

    def hide(value: str, kind: str) -> str:
        if value and value not in names:
            names[value] = f"<{kind} {len(names) + 1}>"
        return names.get(value, value)

    hide(plan["source"]["location"], "place")
    hide(plan["options"].get("connection", ""), "connection")
    for item in items:
        hide(item["path"], "file")
    for ref in plan["refs"]:
        hide(ref, "ref")

    def clean(text: str) -> str:
        for value in sorted(names, key=len, reverse=True):
            text = text.replace(value, names[value])
        return re.sub(r"[\w.+-]+@[\w-]+\.[\w.]+", "<email>", text)

    log = state.folder / "log.ndjson"
    return {
        "id": state.id, "state": state.status,
        "plan": {"adapter": plan["adapter"], "platform": plan["source"]["platform"], "version": plan["source"]["version"],
                 "options": {**plan["options"], "connection": names.get(plan["options"].get("connection", ""), ""),
                             "select": len(plan["options"].get("select") or ())},
                 "revisions": plan["revisions"], "files": plan["files"], "bytes": plan["bytes"],
                 "warnings": sorted({w["code"] for w in plan["warnings"]}), "left_out": len(plan["left_out"])},
        "journal": [{"step": step, "subject": subject[:12]} for step, subject in state.open_steps()],
        "items": {name: sum(i["state"] == name for i in items) for name in sorted({i["state"] for i in items})},
        "failed": [{"file": names[i["path"]], "reason": clean(i["reason"] or "")}
                   for i in items if i["state"] == "failed"][:100],
        "log": [clean(line) for line in log.read_text(encoding="utf-8").splitlines()[-200:]] if log.is_file() else [],
    }


def compare(state: State) -> dict[str, Any]:
    """The source as the plan saw it beside what arrived."""
    plan, items, refs = state.plan(), state.items(), state.get("refs", {})
    return {
        "files": {"source": plan["files"], "result": len({i["path"] for i in items if i["transferred"]})},
        "revisions": {"source": plan["revisions"], "result": len(state.done_revisions())},
        "refs": {"source": len(plan["refs"]), "result": len(refs)},
        "bytes": {"source": plan["bytes"], "result": sum(i["size"] or 0 for i in items if i["transferred"])},
        "renamed": {name: ref for name, ref in refs.items() if ref != "refs/" + name},
        "not_copied": sorted({i["path"] for i in items if not i["transferred"]}),
    }


def _revisions(plan: dict[str, Any]) -> tuple[list[Any], dict[str, list[str]]]:
    """The plan's revisions, and the paths behind each branch and tag."""
    source = source_for(plan)
    try:
        revisions = plans.ordered(source, plan["options"])
        behind = {ref: sorted(item.path for item in source.files(revision.id))
                  for revision in revisions for ref in revision.refs}
    finally:
        source.close()
    return revisions, behind


def tree(plan: dict[str, Any], deepest: int = 3) -> dict[str, Any]:
    """Each branch and tag with its folders, down to `deepest`; what is below a folder is only counted."""
    result = {}
    for ref, paths in sorted(_revisions(plan)[1].items()):
        shown: dict[str, int] = {}
        for path in paths:
            parts = path.split("/")
            name = path if len(parts) <= deepest else "/".join(parts[:deepest]) + "/"
            shown[name] = shown.get(name, 0) + 1
        result[ref] = shown
    return result


def conflicts(root: Path, plan: dict[str, Any]) -> list[dict[str, str]]:
    """Names that cannot arrive as they are: left out, or already used here."""
    found = [{"kind": "left out", "name": item["path"], "reason": item["reason"]} for item in plan["left_out"]]
    found += [{"kind": w["code"], "name": w.get("item", ""), "reason": w["message"]}
              for w in plan["warnings"] if w["code"] == "path"]
    taken = {name.lower() for name, _ in ref_targets(root)} if (root / ".av").is_dir() else set()
    for kind in ("heads", "tags"):
        wanted = [ref.split("/", 1)[1] for ref in plan["refs"] if ref.startswith(kind + "/")]
        for original, name in sorted(flat_names(wanted).items()):
            name = plan["options"].get("rename", {}).get(f"{kind}/{original}", name)
            if name != original:
                found.append({"kind": "name", "name": f"{kind}/{original}", "source": f"{kind}/{original}", "reason": f"is called {name} here"})
            if f"refs/{kind}/{name}".lower() in taken:
                found.append({"kind": "exists", "name": f"{kind}/{name}", "source": f"{kind}/{original}",
                              "reason": "already exists here; the imported one gets the ending -imported"})
    return found


def graph(plan: dict[str, Any]) -> str:
    """The history as a Mermaid graph."""
    revisions, _ = _revisions(plan)
    nodes = {revision.id: f"r{number}" for number, revision in enumerate(revisions)}
    lines = ["graph TD"]
    for revision in revisions:
        label = ", ".join(revision.refs) or revision.id[:10]
        lines.append(f"  {nodes[revision.id]}[\"{label.replace(chr(34), chr(39))}\"]")
        lines += [f"  {nodes[parent]} --> {nodes[revision.id]}" for parent in revision.parents if parent in nodes]
    return "\n".join(lines) + "\n"


def dependencies(plan: dict[str, Any]) -> dict[str, Any]:
    """The project with its datasets, models, runs, pipelines and what it needs from outside."""
    source = source_for(plan)
    try:
        files = [item.path for revision in plans.ordered(source, plan["options"]) for item in source.files(revision.id)]
        recorded = getattr(source, "recorded", None)
        runs = [folder for _, folder, _ in recorded()] if recorded else []
    finally:
        source.close()
    location = plan["source"]["location"]
    return needs.graph(Path(location), location, files, runs)


def impact(project: Path) -> list[dict[str, Any]]:
    """Files of the project that name the old tool, so somebody can change them. Nothing is changed."""
    found = []
    for pattern, names in _PLACES:
        for path in sorted(project.glob(pattern)):
            if not path.is_file() or path.stat().st_size > _MOST:
                continue
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
            hits = [number for number, line in enumerate(lines, 1) if re.search(names, line)]
            if hits:
                found.append({"file": path.relative_to(project).as_posix(), "lines": hits[:20]})
    return found
