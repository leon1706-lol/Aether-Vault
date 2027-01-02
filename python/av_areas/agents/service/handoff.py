"""The handoff snapshot a run leaves for the agent that comes after it."""
from __future__ import annotations

from pathlib import Path

from av_core.errors import AVError
from av_engine import remote
from av_engine.callsite import repository
from av_engine.commitpath import resolve_run_id
from av_engine.repo import load_config
from av_engine.staging import hash_file_safe

from .. import contracts


def write(request: contracts.WriteHandoff, context) -> dict:
    from av_engine.handoff import generate_handoff

    note = Path(request.instructions_file).read_text() if request.instructions_file else request.note
    avh_path, md_path = generate_handoff(
        repository(context), update=request.update, agent_instructions=note, diff_weights=request.diff_weights,
        since=request.since, with_memory=request.with_memory)
    return {"avh_path": str(avh_path), "markdown_path": str(md_path)}


def publish(request: contracts.PublishHandoff, context) -> dict:
    """Uploads the snapshot and links it to the active run. Nothing is queued: a failure is said, not retried."""
    root = repository(context)
    run_id = context.extra.get("run_id", lambda: resolve_run_id(root))()
    if not run_id:
        raise AVError("validation", "No active run (av run start / AV_RUN_ID) — --publish links the .avh to a "
                                    "run, so one must be active.")
    client = context.extra.get("client", lambda: remote.registry(root))()
    if not client.server_available():
        raise AVError("validation", f"Registry unreachable at {load_config(root).get('remote_url')} — "
                                    "could not publish (--publish does not queue; retry once reachable).")
    avh_path = Path(request.avh_path)
    avh_hash = hash_file_safe(str(avh_path))
    if not client.upload_object(avh_path, avh_hash):
        raise AVError("validation", "Failed to upload the .avh object to the registry.")
    answer = remote.send(client, "post", f"/api/runs/{run_id}/avh", json={"avh_object_id": avh_hash}, timeout=30)
    if answer.status_code != 200:
        raise AVError("validation",
                      f"Failed to link the .avh to run {run_id}: HTTP {answer.status_code} {getattr(answer, 'text', '')[:200]}")
    return {"run_id": run_id, "avh_object_id": avh_hash}


def start(request: contracts.Nothing, context) -> dict:
    from av_engine.handoff import init_handoff_dir

    root = repository(context)
    return {"vault_dir": str(init_handoff_dir(root).relative_to(root))}


def _snapshots(context, pattern: str) -> list[Path]:
    folder = repository(context) / "Aether-Handoff" / "snapshots"
    return sorted(folder.glob(pattern)) if folder.exists() else []


def listing(request: contracts.Nothing, context) -> dict:
    return {"snapshots": [entry.stem for entry in _snapshots(context, "*.md")]}


def show(request: contracts.OneSnapshot, context) -> dict:
    matches = _snapshots(context, f"{request.snapshot_id}*.md")
    if not matches:
        raise AVError("validation", f"No snapshot found matching '{request.snapshot_id}'.")
    return {"snapshot_id": matches[-1].stem, "content": matches[-1].read_text(encoding="utf-8")}
