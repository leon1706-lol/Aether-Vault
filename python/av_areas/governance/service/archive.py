"""A registry as a portable, self-checking archive, and back: every object is hashed again on the way in and out."""
from __future__ import annotations

import contextlib
import json
import pathlib

from av_core import sealing as bsec
from av_core.errors import AVError
from av_core.hashing import sha256_file
from av_engine import remote
from av_engine.callsite import repository
from av_engine.fsutil import atomic_write_json

from .. import contracts


def _progress(context, items, label: str):
    """`context.extra["progress"]` may show a bar; without it the items are just iterated."""
    bar = context.extra.get("progress")
    return bar(items, label) if bar else contextlib.nullcontext(iter(items))


def _note(context, text: str, color: str) -> None:
    say = context.extra.get("note")
    if say:
        say(text, color)


def _connected(context):
    client = remote.registry(repository(context))
    if not client.server_available():
        raise AVError("unreachable_queued", f"Registry unreachable at {client.server_url}.")
    return client


def _state_path(out_path, kind: str) -> "pathlib.Path":
    # export and restore each need their OWN "what's already done" bookkeeping, even
    # though both operate on the same ARCHIVE_DIR -- a shared file would let restore's
    # default --resume=True misread export's bookkeeping as its own.
    return out_path / f".{kind}-state.json"


def _load_state(out_path, kind: str) -> dict:
    p = _state_path(out_path, kind)
    if not p.exists():
        return {"completed_objects": [], "completed_commits": [], "completed_refs": []}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"completed_objects": [], "completed_commits": [], "completed_refs": []}


def _save_state(out_path, kind: str, state: dict) -> None:
    atomic_write_json(_state_path(out_path, kind), state)


def _collect_checksum_lists(commits: list[dict]) -> set[str]:
    """The checksum-list objects the commits name (`blocklist`), so that a restored registry still serves ranges."""
    from av_engine import blocklist

    return {digest for commit in commits for info in (commit.get("tree") or {}).values() if isinstance(info, dict)
            for digest in blocklist.entry_digests(info)}


def _collect_exportable_object_hashes(commits: list[dict]) -> set[str]:
    """Every object hash export should actually request from the server, across every
    commit's tree.

    V1.6.0 (Probleme.md real bug): a layer-split/CDC-chunked entry's *whole-file* hash is
    never uploaded to the server at all (`push_objects` deliberately skips it, matching
    `add()`'s storage-saving intent -- see core.py) -- requesting it here always 404'd,
    silently inflating every export's "failed" object count for any project with split
    artifacts even though nothing was actually wrong. A standalone, module-level function
    (not a closure inside `export()`) specifically so this can be unit-tested against a
    plain list of tree dicts, without a live registry.
    """
    hashes: set[str] = set()
    for commit in commits:
        for info in (commit.get("tree") or {}).values():
            layers = info.get("layers") or []
            chunks = info.get("chunks") or []
            if layers or chunks:
                for layer in layers:
                    hashes.add(layer["hash"])
                for chunk in chunks:
                    hashes.add(chunk["hash"])
            else:
                h = info.get("hash")
                if h:
                    hashes.add(h)
    return hashes


def export(request: contracts.ExportArchive, context) -> dict:
    """Commits, refs, tags, runs and objects of the registry into `out_dir`; an interrupted export goes on."""
    client = _connected(context)
    project_id, resume = request.project_id, request.resume
    out_path = pathlib.Path(request.out_dir)
    (out_path / "objects").mkdir(parents=True, exist_ok=True)
    manifest: dict = {"format": 1, "commits": [], "refs": [], "runs": [], "objects": []}
    state = _load_state(out_path, "export") if resume else {"completed_objects": [], "completed_commits": [], "completed_refs": []}
    done_objects = set(state["completed_objects"])

    def _get_json(path: str):
        resp = remote.send(client, "get", path, timeout=60)
        resp.raise_for_status()
        return resp.json()

    # commits (paged) -- include_layers=true is REQUIRED here, or GET /api/commits omits
    # the "tree" key entirely and the object-discovery walk below finds zero hashes.
    offset, limit = 0, 200
    while True:
        q = f"/api/commits?limit={limit}&offset={offset}&include_layers=true"
        if project_id:
            q += f"&project_id={project_id}"
        page = _get_json(q)
        rows = page.get("commits", [])
        manifest["commits"].extend(rows)
        if len(rows) < limit:
            break
        offset += limit

    # /api/refs pages since V1.6.3 (max 5000 per call): an export must be complete, so
    # walk offsets until a short page. Older servers return everything on the first call.
    refs: dict = {}
    ref_offset = 0
    while True:
        q = f"/api/refs?limit=5000&offset={ref_offset}" + (f"&project_id={project_id}" if project_id else "")
        page = _get_json(q) or {}
        refs.update(page)
        if len(page) < 5000:
            break
        ref_offset += 5000
    manifest["refs"] = refs

    # Tags (V1.9.0): name -> {commit_hash, meta} so an annotated tag survives the round trip.
    tags: dict = {}
    tag_offset = 0
    while True:
        q = f"/api/refs?kind=tag&limit=5000&offset={tag_offset}" + (f"&project_id={project_id}" if project_id else "")
        page = _get_json(q) or {}
        for tag_name, tag_hash in page.items():
            try:
                detail = _get_json(f"/api/refs/{tag_name}")
            except Exception:
                detail = {}
            tags[tag_name] = {"commit_hash": tag_hash, "meta": detail.get("meta")}
        if len(page) < 5000:
            break
        tag_offset += 5000
    manifest["tags"] = tags

    try:
        runs = _get_json("/api/runs?limit=1000" + (f"&project_id={project_id}" if project_id else ""))
        manifest["runs"] = runs.get("runs", [])
    except Exception:
        manifest["runs"] = []

    hashes = _collect_exportable_object_hashes(manifest["commits"])
    lists = _collect_checksum_lists(manifest["commits"]) - hashes  # exported when the registry has them

    ok = failed = skipped = 0
    sorted_hashes = sorted(hashes | lists)
    # Progress bar over objects (the expensive part of an export), suppressed in JSON
    # mode -- an agent wants one clean envelope, not a progress bar mixed into it.
    with _progress(context, sorted_hashes, "Downloading objects") as bar:
        for h in bar:
            dest = out_path / "objects" / h[:2] / h[2:]
            this_ok = False
            if h in done_objects and dest.exists():
                ok += 1
                skipped += 1
                this_ok = True
            elif dest.exists():
                ok += 1
                this_ok = True
            else:
                dest.parent.mkdir(parents=True, exist_ok=True)
                # Streamed (8 MiB chunks, hash verified as it lands, temp-file + rename)
                # through the same code path `av fetch`/`clone` use -- an unsplit multi-GB
                # blob never sits in RAM whole (V1.6.3; this used to be `resp.content`).
                if client.download_object(h, dest):
                    ok += 1
                    this_ok = True
                elif h in lists:
                    continue  # a missing list is never an error: readers then use whole pieces
                else:
                    failed += 1
                    _note(context, f"  object {h[:12]}… failed", "yellow")
            manifest["objects"].append({"hash": h, "ok": this_ok})
            if this_ok:
                done_objects.add(h)
                state["completed_objects"] = sorted(done_objects)
                _save_state(out_path, "export", state)  # incremental — a killed export can resume

    (out_path / "manifest.json").write_text(
        json.dumps(manifest, indent=1, sort_keys=True), encoding="utf-8")
    (out_path / bsec.SIG_FILE).unlink(missing_ok=True)
    signature = bsec.sign_manifest(manifest, request.sign_key)
    if signature:
        (out_path / bsec.SIG_FILE).write_text(json.dumps(signature, indent=1, sort_keys=True), encoding="utf-8")

    return {"signed": bool(signature), "dir": str(out_path), "commits": len(manifest["commits"]),
            "refs": len(manifest["refs"]), "tags": len(manifest["tags"]), "runs": len(manifest["runs"]),
            "objects_ok": ok, "objects_failed": failed, "objects_resumed": skipped}


def restore(request: contracts.RestoreArchive, context) -> dict:
    """Uploads an archive again: objects, then commits, then refs, in the order a push uses."""
    client = _connected(context)
    src = pathlib.Path(request.archive_dir)
    manifest_path = src / "manifest.json"
    if not manifest_path.exists():
        raise AVError("validation", f"manifest.json not found in {src}")

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    sig_path = src / bsec.SIG_FILE
    record = json.loads(sig_path.read_text(encoding="utf-8")) if sig_path.is_file() else None
    problem = bsec.verify_manifest(manifest, record, request.trusted_key)
    if problem and not request.allow_unsigned:
        raise AVError("validation", f"Refusing to restore: {problem}. Pass --allow-unsigned only for an archive you trust.")
    failed = 0
    state = _load_state(src, "restore") if request.resume else {"completed_objects": [], "completed_commits": [], "completed_refs": []}
    done_objects = set(state["completed_objects"])
    done_commits = set(state["completed_commits"])
    done_refs = set(state["completed_refs"])

    objects = manifest.get("objects", [])
    ok = dup = obj_resumed = 0
    with _progress(context, objects, "Uploading objects") as bar:
        for entry in bar:
            h = entry["hash"]
            if h in done_objects:
                ok += 1
                obj_resumed += 1
                continue
            fpath = src / "objects" / h[:2] / h[2:]
            if not fpath.exists():
                failed += 1
                _note(context, f"  missing shard {h[:12]}… skipped", "yellow")
                continue
            # Verified and uploaded as a stream (V1.6.3): the shard is hashed in 8 MiB
            # reads and handed to `requests` as an open file, never loaded whole.
            if sha256_file(fpath) != h:
                failed += 1
                _note(context, f"  CORRUPT archive shard {h[:12]}… skipped", "red")
                continue
            with open(fpath, "rb") as shard:
                resp = remote.send(client, "post", f"/api/objects/{h}", data=shard, timeout=120)
            if resp.status_code in (201, 409):
                ok += 1
                if resp.status_code == 409:
                    dup += 1
                done_objects.add(h)
                state["completed_objects"] = sorted(done_objects)
                _save_state(src, "restore", state)
            else:
                failed += 1

    commits = manifest.get("commits", [])
    c_ok = c_dup = commit_resumed = 0
    with _progress(context, commits, "Uploading commits  ") as bar:
        for commit in bar:
            h = commit.get("hash")
            if h and h in done_commits:
                c_ok += 1
                commit_resumed += 1
                continue
            payload = dict(commit)
            payload.pop("timestamp", None)  # server re-stamps from message payload if absent
            resp = remote.send(client, "post", "/api/commits", json=payload, headers={"X-AV-Restore": "1"},
                               timeout=60)
            if resp.status_code in (201, 409):
                c_ok += 1
                if resp.status_code == 409:
                    c_dup += 1
                if h:
                    done_commits.add(h)
                    state["completed_commits"] = sorted(done_commits)
                    _save_state(src, "restore", state)
            else:
                failed += 1

    r_ok = 0
    refs = manifest.get("refs") or {}
    for name, ref_hash in refs.items():
        if name in done_refs:
            r_ok += 1
            continue
        resp = remote.send(client, "put", f"/api/refs/{name}", json={"commit_hash": ref_hash}, timeout=60)
        if resp.status_code == 200:
            r_ok += 1
            done_refs.add(name)
            state["completed_refs"] = sorted(done_refs)
            _save_state(src, "restore", state)
        else:
            failed += 1

    t_ok = 0
    for name, info in (manifest.get("tags") or {}).items():
        resp = remote.send(client, "put", f"/api/refs/{name}", timeout=60,
                           json={"commit_hash": info["commit_hash"], "kind": "tag", "meta": info.get("meta"),
                                 "force": True})
        if resp.status_code == 200:
            t_ok += 1
        else:
            failed += 1

    return {"objects_uploaded": ok, "objects_duplicate": dup, "objects_resumed": obj_resumed,
            "commits": c_ok, "commits_duplicate": c_dup, "commits_resumed": commit_resumed,
            "refs": r_ok, "tags": t_ok, "failed": failed}
