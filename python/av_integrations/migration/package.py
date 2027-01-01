"""Writes an offline package from a plan: what the source holds, signed with the certificate key, and optionally
encrypted and split. The source is only read."""
from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
import zipfile
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from av_engine import casobj
from av_cli import backup_security, machine
from av_engine import staging
from av_plugin_sdk.errors import Damaged
from av_plugin_sdk.types import FileItem, RunRecord

from ..adapters.package import FORMAT, INDEX
from ..core import transfer
from . import certificate, privacy
from . import plan as plans
from .engine import source_for
from .runs import WithRuns
from .state import MigrationError


def write(plan: dict[str, Any], target: Path, *, encrypt: bool = False, on_secret: str = "") -> dict[str, Any]:
    """Makes `target`; returns its name(s), the signer's key fingerprint and what it holds. A package travels, so what
    looks like a password or key is dealt with as in a run: without a rule nothing is written and `secrets` lists them."""
    if target.exists() or target.with_name(target.name + ".001").exists():
        raise MigrationError(f"{target} exists; a package never overwrites a file")
    target.parent.mkdir(parents=True, exist_ok=True)
    source = source_for(plan)
    held = source.inner if isinstance(source, WithRuns) else source  # runs are stored as runs, not as history
    stored: set[str] = set()
    secrets: dict[tuple[str, int, str], dict[str, Any]] = {}

    def screen(name: str, spool: Path) -> bool:
        """Applies the rule to one spooled file; false when it is to be left out."""
        with open(spool, "rb") as handle:
            found = [f for f in privacy.scan(name, handle, personal=False)]
        if not found or on_secret == "import":
            return True
        if on_secret == "redact":
            clean = spool.with_name("clean")
            with open(spool, "rb") as data, open(clean, "wb") as out:
                privacy.redact(data, out)
            clean.replace(spool)
            return True
        secrets.update({(f.path, f.line, f.kind): {"path": f.path, "line": f.line, "kind": f.kind} for f in found})
        return False

    try:
        with tempfile.TemporaryDirectory(dir=target.parent, prefix=".av-package-") as work_name:
            work = Path(work_name)
            zipped = work / "package.zip"
            with zipfile.ZipFile(zipped, "w", zipfile.ZIP_DEFLATED) as archive:

                def put(item: FileItem) -> dict[str, Any] | None:
                    if item.reference:
                        return dict(item.to_json())
                    spool = work / "spool"
                    digest = hashlib.sha256()
                    with held.open(item) as data, open(spool, "wb") as out:
                        for block in iter(lambda: data.read(transfer.CHUNK), b""):
                            digest.update(block)
                            out.write(block)
                    found = digest.hexdigest()
                    if item.hashes.get("sha256", found) != found:
                        raise Damaged(f"{item.path} differs from the hash the source states")
                    if not screen(item.path, spool):
                        return None
                    if on_secret == "redact":
                        found = staging.hash_file_safe(str(spool))
                    if found not in stored:
                        archive.write(spool, f"files/{found}")
                        stored.add(found)
                    return {**item.to_json(), "size": spool.stat().st_size, "key": f"package:{found}",
                            "hashes": {"sha256": found}}

                def listed(items: Iterable[FileItem]) -> list[dict[str, Any]]:
                    return [entry for item in items if (entry := put(item)) is not None]

                revisions = plans.ordered(held, plan["options"])
                files = {revision.id: listed(held.files(revision.id)) for revision in revisions}
                runs = []
                for run in held.runs(plans.scope(plan["options"])):
                    record = dict(run.to_json())
                    record["artifacts"] = []
                    spool = work / "spool"
                    spool.write_bytes(json.dumps(record, indent=1, sort_keys=True, default=str).encode())
                    if not screen(f"run {run.id}", spool):
                        continue
                    record = json.loads(spool.read_bytes()) if on_secret == "redact" else record
                    record["artifacts"] = listed(run.artifacts)
                    runs.append(RunRecord.from_json(record).to_json())
                if secrets and on_secret != "exclude":
                    return {"secrets": sorted(secrets.values(), key=lambda f: (f["path"], f["line"]))}
                body: dict[str, Any] = {
                    "format": FORMAT, "platform": plan["source"]["platform"], "location": plan["source"]["location"],
                    "adapter_version": plan["adapter"]["version"], "plan_hash": plan["hash"],
                    "revisions": [revision.to_json() for revision in revisions], "files": files, "runs": runs}
                body = json.loads(json.dumps(body, sort_keys=True, default=str))
                signature = casobj.sign_object(body, certificate.key_folder())
                if signature is None:
                    raise MigrationError("a package is signed; install it with `pip install 'aether-vault[sign]'`")
                archive.writestr(INDEX, json.dumps({**body, "signature": signature}, sort_keys=True))
            if encrypt:
                sealed = work / "sealed"
                try:
                    backup_security.encrypt_file(zipped, sealed, backup_security.passphrase())
                except backup_security.BackupSecurityError as error:
                    raise MigrationError(str(error)) from error
                zipped = sealed
            names = _place(zipped, target)
    finally:
        source.close()
    return {"files": names, "encrypted": encrypt, "contents": len(stored), "revisions": len(body["revisions"]),
            "signed_with": certificate.fingerprint_of(certificate.key_folder()), "secrets": [],
            "left_out": sorted({path for path, _line, _kind in secrets})}


def _place(made: Path, target: Path) -> list[str]:
    """Moves the finished file into place, cut into pieces where the disk cannot hold it whole."""
    kind = (machine.filesystem_type(target.parent) or "").upper()
    if not (kind == "FAT32" and made.stat().st_size > machine.FAT32_MAX_FILE):
        shutil.move(made, target)
        return [str(target)]
    names: list[str] = []
    with open(made, "rb") as whole:
        number = 1
        while True:
            piece = target.with_name(f"{target.name}.{number:03d}")
            with open(piece, "wb") as out:
                left = machine.FAT32_MAX_FILE
                while left and (block := whole.read(min(left, transfer.CHUNK))):
                    out.write(block)
                    left -= len(block)
            if not piece.stat().st_size:
                piece.unlink()
                return names
            names.append(str(piece))
            number += 1
