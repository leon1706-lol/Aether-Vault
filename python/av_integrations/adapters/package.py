"""An offline package made by `av migrate from NAME SOURCE --package FILE`: one signed zip, encrypted if a passphrase
was given, split into `.001`, `.002` ... on disks that cannot hold a large file. Signature and every hash are checked;
nothing is fetched from anywhere."""
from __future__ import annotations

import contextlib
import json
import re
import shutil
import tempfile
import zipfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any, BinaryIO, ClassVar

from av_core import signing
from av_engine import casobj
from av_cli import backup_security
from av_engine import staging
from av_plugin_sdk.base import Source
from av_plugin_sdk.errors import Damaged, NotFound, Unsupported
from av_plugin_sdk.mapping import Field
from av_plugin_sdk.types import Detection, FileItem, Inspection, Revision, RunRecord, Scope, Warn

FORMAT = "migration-package/1.0"
INDEX = "package.json"
PART = ".001"


def parts(path: Path) -> list[Path]:
    """The file itself, or `FILE.001`, `FILE.002` ... in order."""
    if not path.name.endswith(PART):
        return [path]
    found = []
    number = 1
    while (piece := path.with_name(f"{path.name[:-len(PART)]}.{number:03d}")).is_file():
        found.append(piece)
        number += 1
    return found


_SHA256 = re.compile(r"[0-9a-f]{64}")


class PackageSource(Source):
    """An offline package file."""

    VERSION = "1.0.0"
    LEVEL = 3
    TESTED = "real"
    SUMMARY = "A signed offline package"
    MAPPING: ClassVar[tuple[Field, ...]] = (
        Field("files", "file"), Field("history, authors and messages", "commits"), Field("runs", "runs"),
        Field("anything the source adapter could not map", kind="not-mapped"))

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._work: Path | None = None
        self._zip: zipfile.ZipFile | None = None
        self._body: dict[str, Any] = {}
        self.signer = ""

    def detect(self, location: str) -> Detection | None:
        path = Path(location)
        if not path.is_file():
            return None
        with open(path, "rb") as handle:
            head = handle.read(len(backup_security.MAGIC))
        found = head == backup_security.MAGIC and ".avpkg" in path.name
        if not found and head.startswith(b"PK"):
            with contextlib.suppress(zipfile.BadZipFile, OSError), zipfile.ZipFile(path) as archive:
                found = INDEX in archive.namelist()
        return Detection("package", str(path.resolve())) if found else None

    def _open_package(self, location: str) -> zipfile.ZipFile:
        if self._zip:
            return self._zip
        path = Path(location)
        pieces = parts(path)
        if not pieces or not pieces[0].is_file():
            raise NotFound(f"the package {path} is not there")
        self._work = Path(tempfile.mkdtemp(prefix="av-package-"))
        whole = pieces[0]
        if len(pieces) > 1:
            whole = self._work / "joined"
            with open(whole, "wb") as out:
                for piece in pieces:
                    with open(piece, "rb") as handle:
                        shutil.copyfileobj(handle, out)
        with open(whole, "rb") as handle:
            encrypted = handle.read(len(backup_security.MAGIC)) == backup_security.MAGIC
        if encrypted:
            clear = self._work / "clear"
            try:
                backup_security.decrypt_file(whole, clear, backup_security.passphrase())
            except backup_security.BackupSecurityError as error:
                raise Unsupported(str(error), next_step=f"Set ${backup_security.ENCRYPTION_ENV_VAR} and try again.") from error
            whole = clear
        try:
            self._zip = zipfile.ZipFile(whole)
            document = json.loads(self._zip.read(INDEX))
        except (zipfile.BadZipFile, KeyError, ValueError, OSError) as error:
            raise Damaged(f"{path.name} is not a readable migration package") from error
        ok, why = casobj.verify_object(document)
        if not ok or document.get("format") != FORMAT:
            raise Damaged(f"the package's signature does not check out ({why or 'another format'})",
                          next_step="Ask for the package again; do not use this one.")
        self.signer = signing.fingerprint(bytes.fromhex(document["signature"]["public_key"]))
        self._body = document
        return self._zip

    def inspect(self, location: str, scope: Scope) -> Inspection:
        self._open_package(location)
        files = [item for listed in self._body["files"].values() for item in listed]
        return Inspection(
            "package", str(Path(location).resolve()), self._body["adapter_version"],
            revisions=len(self._body["revisions"]), files=len(files), bytes=sum(item["size"] for item in files),
            runs=len(self._body["runs"]),
            warnings=(Warn("package", f"made from {self._body['platform']}, signed with key {self.signer}", ""),),
            details={"platform": self._body["platform"], "location": self._body["location"]})

    def revisions(self, scope: Scope, after: str | None = None) -> Iterator[Revision]:
        for record in self._body["revisions"]:
            yield Revision.from_json({**record, "extra": {**record.get("extra", {}),
                                                          "packaged_from": self._body["platform"]}})

    def files(self, revision: str) -> Iterator[FileItem]:
        for record in self._body["files"].get(revision, []):
            yield FileItem.from_json(record)

    def runs(self, scope: Scope, after: str | None = None) -> Iterator[RunRecord]:
        for record in self._body["runs"]:
            yield RunRecord.from_json(record)

    def open(self, item: FileItem, offset: int = 0) -> BinaryIO:
        if item.reference:
            raise Unsupported(f"{item.path} was only referenced when the package was made")
        digest = str(item.hashes.get("sha256", ""))
        if not _SHA256.fullmatch(digest):  # it names a file below: a signature says who wrote it, not that it is sane
            raise Damaged(f"the package gives no usable SHA-256 for {item.path}")
        assert self._zip is not None and self._work is not None
        kept = self._work / digest
        if not kept.is_file():
            try:
                with self._zip.open(f"files/{digest}") as data, open(kept.with_name(digest + ".part"), "wb") as out:
                    shutil.copyfileobj(data, out)
            except (KeyError, zipfile.BadZipFile) as error:
                raise Damaged(f"the package lacks or damages {item.path}") from error
            if staging.hash_file_safe(str(kept.with_name(digest + ".part"))) != digest:
                raise Damaged(f"{item.path} in the package differs from what was signed")
            kept.with_name(digest + ".part").replace(kept)
        stream = open(kept, "rb")
        stream.seek(offset)
        return stream

    def close(self) -> None:
        if self._zip:
            self._zip.close()
            self._zip = None
        if self._work:
            shutil.rmtree(self._work, ignore_errors=True)
            self._work = None
