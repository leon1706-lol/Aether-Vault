"""The plan: what would be copied, left out and why, and how much. The same source and options give the same plan and
the same id; time estimates stay outside the hash."""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import time
from dataclasses import replace
from typing import Any, Iterable

from av_plugin_sdk.base import Source
from av_plugin_sdk.errors import PluginError
from av_plugin_sdk.types import FileItem, Revision, Scope

from ..core import http
from ..core.limits import DEFAULT, Budget, Limits, check_paths
from ..rules.history import order_revisions
from ..rules.refnames import flat_names
from . import advice
from .runs import ADDITIVE
from .state import MigrationError

FORMAT = "migration-plan/1.0"
OPTIONS: dict[str, Any] = {"mode": "history", "select": [], "since": "", "verify": "full", "connection": "", "rename": {}}
VERIFY = ("full", "sample", "none")
#: reference: nothing is copied; hybrid: the newest of every branch and tag is copied, older history is referenced
MODES = ("history", "snapshot", "reference", "hybrid")


def identity(item: FileItem, revision: str) -> str:
    """Equal for two files that are known to have the same content."""
    if item.key:
        return f"key:{item.key}"
    for name in ("sha256", "sha1", "md5", "git-blob"):
        if name in item.hashes:
            return f"{name}:{item.hashes[name].lower()}"
    return f"at:{revision}\0{item.path}"


def options(**given: Any) -> dict[str, Any]:
    unknown = sorted(set(given) - set(OPTIONS))
    if unknown:
        raise MigrationError(f"unknown options: {', '.join(unknown)}")
    result = {**OPTIONS, **given, "select": sorted(given.get("select") or []), "rename": dict(given.get("rename") or {})}
    for old, new in result["rename"].items():
        if old.split("/", 1)[0] not in ("heads", "tags") or flat_names([new])[new] != new:
            raise MigrationError(f"--rename takes heads/NAME=NEW or tags/NAME=NEW with a valid new name, not {old}={new}")
    if result["verify"] not in VERIFY or result["mode"] not in MODES:
        raise MigrationError(f"verify is one of {', '.join(VERIFY)}; mode is one of {', '.join(MODES)}")
    return result


def scope(chosen: dict[str, Any]) -> Scope:
    return Scope(tuple(chosen["select"]), chosen["mode"] != "snapshot", chosen["since"])


def ordered(source: Source, chosen: dict[str, Any], limits: Limits = DEFAULT) -> list[Revision]:
    """The revisions to import, parents first. A snapshot keeps the newest of every ref, without its ancestors."""
    found = list(source.revisions(scope(chosen)))
    if len(found) > limits.files:
        raise MigrationError("the source holds too many revisions")
    by_id = {revision.id: revision for revision in found}
    if chosen["mode"] == "snapshot" or chosen["since"]:
        # a run's commit adds to the one before it, so a snapshot needs the whole chain of an experiment
        keep = {r.id for r in found if r.refs or r.extra.get(ADDITIVE)} if chosen["mode"] == "snapshot" else set(by_id)
        found = [_with_parents(r, tuple(p for p in r.parents if p in keep)) for r in found if r.id in keep]
        by_id = {revision.id: revision for revision in found}
    order, why = order_revisions([(r.id, r.parents) for r in found])
    if why:
        raise MigrationError(f"the source's history cannot be followed ({why})")
    return [by_id[name] for name in order]


def _with_parents(revision: Revision, parents: tuple[str, ...]) -> Revision:
    changed: Revision = Revision.from_json({**revision.to_json(), "parents": list(parents)})
    return changed


def pinned(plan: dict[str, Any], found: list[Revision]) -> list[Revision]:
    """The revisions the plan saw, with the branches and tags where they were then; newer ones are left out."""
    by_id = {revision.id: revision for revision in found}
    gone = [name for name in plan["ids"] if name not in by_id]
    if gone:
        raise MigrationError(f"the source no longer holds {gone[0]}; make a new plan with `av migrate plan`")
    tips: dict[str, list[str]] = {}
    for ref, name in plan["tips"].items():
        tips.setdefault(name, []).append(ref)
    return [Revision.from_json({**by_id[name].to_json(), "refs": sorted(tips.get(name, []))}) for name in plan["ids"]]


def flat(plan: dict[str, Any]) -> dict[str, Any]:
    """A plan as a job carries it: written by hand (choices at the top) or by `av migrate plan` (under `options`,
    with the adapter named in a block), read the same way."""
    options = plan.get("options")
    out = {**options, **plan} if isinstance(options, dict) else dict(plan)
    adapter = out.get("adapter")
    out["adapter"] = str((adapter.get("name") if isinstance(adapter, dict) else adapter) or "")
    return out


#: words in a licence name that rule out copying or passing it on, or may (the reader decides, AV only says so)
_RESTRICTIVE = re.compile(r"proprietary|all[ -]rights|no[ -]?redistribution|research[ -]only|confidential|-nd\b|^other$",
                          re.IGNORECASE)


def licence_warnings(named: Iterable[object]) -> list[dict[str, str]]:
    found = sorted({str(value) for value in named if value and _RESTRICTIVE.search(str(value))})
    return [{"code": "licence", "item": value,
             "message": f"the licence '{value}' may forbid copying or sharing; check it before you go on"}
            for value in found]


def pinned_files(source: Source) -> dict[str, Any]:
    """The hashes of an installed plugin's files; a built-in source has none."""
    files = getattr(getattr(source, "inner", source), "FILES", None)
    return {"files": files} if files else {}


def make(source: Source, platform: str, location: str, chosen: dict[str, Any], limits: Limits = DEFAULT) -> dict[str, Any]:
    http.DEPRECATED.clear()
    seen = source.inspect(location, scope(chosen))
    revisions = ordered(source, chosen, limits)
    budget = Budget(limits)
    contents: dict[str, int] = {}
    paths: dict[str, None] = {}
    listing = hashlib.sha256()
    largest: tuple[int, FileItem | None] = (0, None)
    for revision in revisions:
        listing.update(f"r {revision.id} {' '.join(revision.parents)} {' '.join(revision.refs)}\n".encode())
        for item in source.files(revision.id):
            paths.setdefault(item.path)
            name = identity(item, revision.id)
            listing.update(f"f {item.path}\0{item.size}\0{name}\n".encode())
            if name not in contents:
                contents[name] = item.size
                budget.add(item.size)
                if item.size > largest[0]:
                    largest = (item.size, item)
    problems = check_paths(paths, limits)
    if os.name == "nt":  # a Windows repository cannot hold these names at all
        problems = [replace(p, refused=True) if p.reason.startswith("not possible on Windows") else p for p in problems]
    plan: dict[str, Any] = {
        "format": FORMAT,
        "source": {"platform": platform, "location": seen.location, "version": seen.version},
        "adapter": {"name": platform, "version": getattr(source, "VERSION", "0"), **pinned_files(source)},
        "options": chosen,
        "revisions": len(revisions),
        "ids": [revision.id for revision in revisions],
        "tips": {ref: revision.id for revision in revisions for ref in revision.refs},
        "files": len(paths),
        "bytes": budget.bytes,
        "refs": sorted({ref for revision in revisions for ref in revision.refs}),
        "left_out": [{"path": p.path, "reason": p.reason} for p in problems if p.refused],
        "warnings": [w.to_json() for w in seen.warnings]
        + [{"code": "path", "message": p.reason, "item": p.path} for p in problems if not p.refused]
        + [{"code": "deprecated", "message": message, "item": host} for host, message in sorted(http.DEPRECATED.items())]
        + licence_warnings([seen.details.get("license"), *(revision.extra.get(key) for revision in revisions
                                                           for key in ("license", "licence", "licenseName"))]),
        "listing": listing.hexdigest(),
    }
    region = advice.bucket_region(seen.location, os.environ)
    if region:
        plan["regions"] = {"source": region}
    plan["data_path"] = advice.data_path(seen.location, _sign_in_address(chosen["connection"]))
    plan["encrypted"] = all(step["encrypted"] is not False for step in plan["data_path"])
    plan["hash"] = digest(plan)
    plan["id"] = "mig_" + plan["hash"][:8]
    plan["estimate"] = estimate(source, largest[1], budget.bytes)
    plan["advice"] = advice.build(source, plan, len(contents))
    return plan


def digest(plan: dict[str, Any]) -> str:
    fixed = {k: v for k, v in plan.items() if k not in ("hash", "id", "estimate", "advice")}
    return hashlib.sha256(json.dumps(fixed, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _sign_in_address(name: str) -> str:
    if not name:
        return ""
    from av_engine import accounts_store

    try:
        return str(accounts_store.connection(name).get("url") or "")
    except accounts_store.AccountError:  # a sign-in lent to a worker has no local record
        return ""


def validate(plan: Any) -> None:
    if not isinstance(plan, dict) or plan.get("format") != FORMAT:
        raise MigrationError(f"this is not a {FORMAT} plan")
    if plan.get("hash") != digest(plan) or plan.get("id") != "mig_" + str(plan.get("hash"))[:8]:
        raise MigrationError("the plan was changed after it was made; make it again")


def estimate(source: Source, sample: FileItem | None, total: int, seconds: float = 5.0, most: int = 32 << 20) -> dict[str, Any]:
    """A range in seconds from reading the largest file for a moment."""
    if sample is None:
        return {"seconds": [0, 1]}
    read, start = 0, time.monotonic()
    with contextlib.suppress(PluginError, OSError), source.open(sample) as data:  # an estimate never stops a run
        while read < min(sample.size, most) and time.monotonic() - start < seconds:
            block = data.read(1 << 20)
            if not block:
                break
            read += len(block)
    rate = read / max(time.monotonic() - start, 1e-3)
    if not rate:
        return {"seconds": [0, 1]}
    # storing hashes and writes every byte again, hence the upper end
    return {"sample_bytes_per_second": int(rate), "seconds": [int(total / rate), int(total / rate * 3) + 1]}
