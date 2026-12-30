"""Sealed job inputs (`driver-job-1.0`). `seal` pins a version, downloads, verifies and protects its files and writes a bundle
of their exact hashes; `run` mounts exactly that and records what was read; `verify` checks both later, also elsewhere.

A job controls what comes through its mount, not the other files on the computer."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import time
import uuid
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from av_driver.core import faults
from av_driver.core.files import atomic_write_json, driver_home, read_versioned
from av_driver.errors import DriverError
from av_driver.rules import seal as rule
from av_sdk import storage

SCHEMA = "driver-job-1.0"
VERSION = 1
DEFAULT_DAYS = 30
ENV_MOUNT = "AV_JOB_MOUNT"
PLACEHOLDER = "{mount}"


def pin_name(job_id: str) -> str:
    return f"job-{job_id}"


def digest_of(bundle: dict[str, Any]) -> str:
    body = {k: v for k, v in bundle.items() if k not in ("digest", "signature")}
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _record_path(job_id: str) -> Path:
    return driver_home() / "jobs" / f"{job_id}.json"


def _record(job_id: str) -> dict[str, Any]:
    """What this computer remembers of a job it sealed; empty on any other computer."""
    return read_versioned(_record_path(job_id), VERSION, {})


def build(snapshot: Any, repo: str, days: float, now: float | None = None) -> dict[str, Any]:
    """The bundle for `snapshot`, without digest or signature."""
    if days <= 0:
        raise DriverError("validation", "a job must stay valid for more than 0 days")
    now = time.time() if now is None else now
    files = [{"path": path, "hash": entry.hash, "size": entry.size} for path, entry in sorted(snapshot.files.items())]
    return {"version": VERSION, "schema": SCHEMA, "job": uuid.uuid4().hex[:16], "repo": repo, "commit": snapshot.commit,
            "files": files, "created": int(now), "expires": int(now + days * 86400)}


def finish(bundle: dict[str, Any], root: str | None, out: Path) -> dict[str, Any]:
    """Digest, signature (when `root` has a signing key), the local record, and the file."""
    bundle["digest"] = digest_of(bundle)
    signature = None if root is None else storage.sign_document(bundle, root)
    if signature is not None:
        bundle["signature"] = signature
    record = _record_path(bundle["job"])
    record.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(record, {"version": VERSION, "digest": bundle["digest"], "released": False})
    faults.point("job.mid-seal")
    out.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(out, bundle)
    return bundle


def load(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise DriverError("not_found", f"there is no job file {path}")
    bundle = read_versioned(path, VERSION, {})
    if bundle.get("schema") != SCHEMA or not all(k in bundle for k in ("job", "repo", "commit", "files", "expires", "digest")):
        raise DriverError("validation", f"{path} is not an AV Driver job")
    if not _well_formed(bundle):
        raise DriverError("validation", f"{path} is damaged: a field of the job has the wrong form")
    return bundle


def _well_formed(bundle: dict[str, Any]) -> bool:
    """The job id names a record file on this computer, so it may only be what `build` makes."""
    files = bundle["files"]
    return (isinstance(bundle["job"], str) and re.fullmatch("[0-9a-f]{16}", bundle["job"]) is not None
            and isinstance(bundle["repo"], str) and type(bundle["expires"]) is int and isinstance(files, list)
            and all(isinstance(f, dict) and isinstance(f.get("path"), str) and isinstance(f.get("hash"), str) for f in files))


def checked(bundle: dict[str, Any], require_signed: bool = False, signer: str | None = None) -> dict[str, Any]:
    """Raises when the bundle was changed (or is not signed as demanded); says who signed it."""
    record = _record(str(bundle["job"]))
    if bundle["digest"] != digest_of(bundle) or record.get("digest", bundle["digest"]) != bundle["digest"]:
        raise DriverError("integrity_failed", "the job file was changed after it was sealed")
    signature = bundle.get("signature")
    key = None
    if signature is not None:
        valid, reason = storage.verify_document(bundle)
        if not valid:
            raise DriverError("integrity_failed", f"the job file's signature does not hold: {reason}")
        key = str(signature.get("public_key"))
    if (require_signed or signer) and key is None:
        raise DriverError("integrity_failed", "the job file is not signed")
    if signer and key != signer:
        raise DriverError("integrity_failed", "the job file was signed with another key")
    return {"signed": key is not None, "signer": key, "released": bool(record.get("released"))}


def _pairs(files: Sequence[tuple[str, str]], ids: dict[str, int]) -> list[tuple[int, int]]:
    return [(ids.setdefault(path, len(ids)), ids.setdefault("\0" + content, len(ids))) for path, content in files]


def admit(bundle: dict[str, Any], snapshot: Any, released: bool, now: float | None = None) -> None:
    """Refuses unless the version found holds exactly the sealed files and the job is still live."""
    now = time.time() if now is None else now
    ids: dict[str, int] = {}
    sealed = _pairs([(str(f["path"]), str(f["hash"])) for f in bundle["files"]], ids)
    tree = _pairs([(path, entry.hash) for path, entry in snapshot.files.items()], ids)
    if rule.runnable(snapshot.commit == bundle["commit"], released, int(now), int(bundle["expires"]), sealed, tree):
        return
    if released:
        raise DriverError("validation", "this job was released; seal it again")
    if now >= int(bundle["expires"]):
        raise DriverError("validation", "this job has expired; seal it again")
    raise DriverError("integrity_failed", "the version does not hold exactly the sealed files")


def receipt_path(bundle_path: Path) -> Path:
    return bundle_path.with_name(bundle_path.stem + ".receipt.json")


def run_command(command: Sequence[str], mount: str) -> int:
    """Without a shell; the mount is in `AV_JOB_MOUNT` and replaces `{mount}` in the arguments."""
    argv = [a.replace(PLACEHOLDER, mount) for a in command]
    argv[0] = shutil.which(argv[0]) or argv[0]
    try:
        return subprocess.call(argv, env={**os.environ, ENV_MOUNT: mount})  # noqa: S603 - the user's own command
    except OSError as error:
        raise DriverError("validation", f"cannot start {command[0]}: {error}") from error


def release(bundle: dict[str, Any], cache: Any) -> None:
    cache.unpin(pin_name(str(bundle["job"])))
    faults.point("job.before-release")
    record = _record_path(str(bundle["job"]))
    record.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(record, {"version": VERSION, "digest": bundle["digest"], "released": True})


def compare_receipt(bundle: dict[str, Any], receipt: dict[str, Any]) -> list[str]:
    """What the receipt names that was not sealed."""
    sealed = {(str(f["path"]), str(f["hash"])) for f in bundle["files"]}
    problems = [f"{f.get('path')} was not sealed" for f in receipt.get("files", [])
                if (str(f.get("path")), str(f.get("hash"))) not in sealed or f.get("commit") != bundle["commit"]]
    if receipt.get("job") != bundle["job"]:
        problems.append("the receipt belongs to another job")
    return problems
