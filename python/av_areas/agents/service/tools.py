"""Tool manifests: what an improver version's sandbox jobs may touch, kept on this computer and, if wanted, published
as a durable version."""
from __future__ import annotations

from av_core.errors import AVError
from av_engine import remote
from av_engine.callsite import repository
from av_engine.repo import load_config

from .. import contracts
from .manifest import load_manifest, save_manifest, verify_spec_against_manifest
from .shared import upload


def show(request: contracts.OneImprover, context) -> dict:
    return load_manifest(repository(context), request.improver_id)


def set_manifest(request: contracts.SetManifest, context) -> dict:
    root = repository(context)
    manifest = dict(load_manifest(root, request.improver_id))
    if request.writable_paths:
        manifest["writable_paths"] = list(request.writable_paths)
    if request.network is not None:
        manifest["network"] = request.network
    if request.network_destinations:
        manifest["network_destinations"] = list(request.network_destinations)
    if request.gpu is not None:
        manifest["gpu"] = request.gpu
    save_manifest(root, request.improver_id, manifest)

    published_id = None
    if request.publish:
        client = remote.registry(root)
        if not client.server_available():
            raise AVError("unreachable_queued", "Registry unreachable — cannot publish (saved locally).")
        object_id = upload(root, client, manifest, "manifest")
        published_id = remote.call(client, "post", "/api/tool-manifests", failed="Registry rejected the manifest", json={
            "project_id": load_config(root)["project_id"], "improver_id": request.improver_id,
            "object_id": object_id}).get("id")
    return {"improver_id": request.improver_id, "manifest": manifest, "published_id": published_id}


def verify(request: contracts.VerifyManifest, context) -> dict:
    """Whether a sandbox job asking for this would be let through. Touches nothing."""
    manifest = load_manifest(repository(context), request.improver_id)
    allowed, reason = verify_spec_against_manifest(request.spec, manifest)
    return {"allowed": allowed, "reason": reason}
