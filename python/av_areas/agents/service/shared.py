"""What several agents services do: publish a document to the registry, and fetch one back."""
from __future__ import annotations

from pathlib import Path

from av_core.errors import AVError
from av_engine import casobj

WHY_IMPROVER = "improver versioning needs the registry (no offline queue for this artifact type yet)."


def upload(root: Path, client, document: dict, what: str) -> str:
    """Stores `document` as an object and uploads it; returns its id."""
    object_id = casobj.write_object(root, document)
    if not client.upload_object(casobj.object_path(root, object_id), object_id):
        raise AVError("unreachable_queued", f"Failed to upload the {what} object.")
    return object_id


def fetch(root: Path, client, object_id: str) -> dict | None:
    """The document behind an id, downloaded when this computer does not have it."""
    document = casobj.read_object(root, object_id)
    if document is None and client.download_object(object_id, casobj.object_path(root, object_id)):
        document = casobj.read_object(root, object_id)
    return document
