"""Where object bytes live: the registry's own disk, an S3 bucket (AWS, Google, Hetzner, MinIO) or Azure Blob.

Every backend answers the same five calls, keyed by the object's hash. The S3 and Azure libraries are optional extras."""
from __future__ import annotations

import os
import re
import shutil
import uuid
from pathlib import Path
from typing import Iterator
from urllib.parse import urlsplit

from av_core import codec as objcodec

CHUNK = 1024 * 1024
RESTORE_DAYS = 3  # how long a restored S3 copy stays readable
_HEX64 = re.compile(r"[0-9a-f]{64}")


class BackendError(Exception):
    pass


def _key(prefix: str, tenant_id: str, sha256: str) -> str:
    if not _HEX64.fullmatch(sha256):
        raise BackendError("object hash must be 64 lowercase hex characters")
    return "/".join(p for p in (prefix.strip("/"), tenant_id, sha256[:2], sha256[2:]) if p)


class LocalBackend:
    def __init__(self, storage, cas_tenant_id: str | None):
        self.storage, self.tenant = storage, cas_tenant_id

    def put(self, sha256: str, path: Path) -> None:
        target = self.storage._object_path(sha256, self.tenant)
        target.parent.mkdir(parents=True, exist_ok=True)
        temp = target.with_name(f"{target.name}.tmp.{uuid.uuid4().hex}")
        shutil.copyfile(path, temp)
        os.replace(temp, target)

    def open(self, sha256: str, start: int = 0, length: int | None = None) -> Iterator[bytes]:
        path = self.storage.get_object_path(sha256, self.tenant)
        if path is None:
            raise BackendError("object not found on disk")
        skip, left = start, length
        for chunk in objcodec.iter_object(path, CHUNK):
            if skip >= len(chunk):
                skip -= len(chunk)
                continue
            chunk, skip = chunk[skip:], 0
            if left is not None:
                chunk, left = chunk[:left], left - len(chunk[:left])
            if chunk:
                yield chunk
            if left == 0:
                return

    def stat(self, sha256: str) -> int | None:
        return self.storage.get_object_size(sha256, self.tenant)

    def cool(self, sha256: str) -> None:
        raise BackendError("the registry's disk has no colder class")

    def delete(self, sha256: str) -> None:
        """Only this tenant's own file: a flat file from before isolation may serve other tenants."""
        self.storage._object_path(sha256, self.tenant).unlink(missing_ok=True)

    def list(self) -> Iterator[tuple[str, int]]:
        root = self.storage.objects_dir / self.tenant if self.tenant else self.storage.objects_dir
        for path in root.glob("*/*"):
            if path.is_file() and _HEX64.fullmatch(path.parent.name + path.name):
                yield path.parent.name + path.name, self.storage.raw_size(path)


class S3Backend:
    def __init__(self, config: dict, tenant_id: str):
        try:
            import boto3
        except ImportError:
            raise BackendError("S3 storage needs: pip install aether-vault[s3]")
        self.bucket, self.prefix, self.tenant = config["bucket"], config.get("prefix", ""), tenant_id
        self.client = boto3.client(
            "s3", region_name=config.get("region") or None, endpoint_url=config.get("endpoint_url") or None,
            aws_access_key_id=config["access_key_id"], aws_secret_access_key=config["secret_access_key"])

    def _call(self, name: str, **kwargs):
        from boto3.exceptions import Boto3Error
        from botocore.exceptions import BotoCoreError, ClientError

        try:
            return getattr(self.client, name)(**kwargs)
        except (Boto3Error, BotoCoreError, ClientError, OSError) as exc:
            raise BackendError(f"S3 {name} failed: {type(exc).__name__}: {str(exc)[:200]}")

    def put(self, sha256: str, path: Path) -> None:
        self._call("upload_file", Filename=str(path), Bucket=self.bucket, Key=_key(self.prefix, self.tenant, sha256))

    def open(self, sha256: str, start: int = 0, length: int | None = None) -> Iterator[bytes]:
        wanted = {}
        if start or length is not None:
            wanted["Range"] = f"bytes={start}-{'' if length is None else start + length - 1}"
        body = self._call("get_object", Bucket=self.bucket, Key=_key(self.prefix, self.tenant, sha256), **wanted)["Body"]
        with body:
            yield from iter(lambda: body.read(CHUNK), b"")

    def stat(self, sha256: str) -> int | None:
        from botocore.exceptions import ClientError

        try:
            return self.client.head_object(Bucket=self.bucket, Key=_key(self.prefix, self.tenant, sha256))[
                "ContentLength"]
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") in ("404", "NoSuchKey", "NotFound"):
                return None
            raise BackendError(f"S3 head_object failed: {exc}")

    def delete(self, sha256: str) -> None:
        self._call("delete_object", Bucket=self.bucket, Key=_key(self.prefix, self.tenant, sha256))

    def cool(self, sha256: str) -> None:
        key = _key(self.prefix, self.tenant, sha256)
        self._call("copy", CopySource={"Bucket": self.bucket, "Key": key}, Bucket=self.bucket, Key=key,
                   ExtraArgs={"StorageClass": "GLACIER", "MetadataDirective": "COPY"})

    def restore(self, sha256: str) -> bool:
        """True when the object can be read now; otherwise a restore is under way (asked for here if needed)."""
        key = _key(self.prefix, self.tenant, sha256)
        head = self._call("head_object", Bucket=self.bucket, Key=key)
        if head.get("StorageClass") not in ("GLACIER", "DEEP_ARCHIVE"):
            return True
        state = head.get("Restore")
        if state is None:
            self._call("restore_object", Bucket=self.bucket, Key=key,
                       RestoreRequest={"Days": RESTORE_DAYS, "GlacierJobParameters": {"Tier": "Standard"}})
            state = self._call("head_object", Bucket=self.bucket, Key=key).get("Restore", "")
        return 'ongoing-request="false"' in state

    def list(self) -> Iterator[tuple[str, int]]:
        prefix = "/".join(p for p in (self.prefix.strip("/"), self.tenant) if p) + "/"
        token = {}
        while True:
            page = self._call("list_objects_v2", Bucket=self.bucket, Prefix=prefix, **token)
            for item in page.get("Contents", []):
                yield item["Key"][len(prefix):].replace("/", ""), item["Size"]
            if not page.get("IsTruncated"):
                return
            token = {"ContinuationToken": page["NextContinuationToken"]}


class AzureBackend:
    def __init__(self, config: dict, tenant_id: str):
        try:
            from azure.storage.blob import BlobServiceClient
        except ImportError:
            raise BackendError("Azure storage needs: pip install aether-vault[azure]")
        self.prefix, self.tenant = config.get("prefix", ""), tenant_id
        try:
            service = BlobServiceClient.from_connection_string(config["connection_string"])
        except ValueError:
            raise BackendError("not a valid Azure connection string")
        self.url = service.url
        self.container = service.get_container_client(config["container"])

    def _blob(self, sha256: str):
        return self.container.get_blob_client(_key(self.prefix, self.tenant, sha256))

    def _call(self, what: str, action):
        from azure.core.exceptions import AzureError

        try:
            return action()
        except (AzureError, OSError) as exc:
            raise BackendError(f"Azure {what} failed: {type(exc).__name__}: {str(exc)[:200]}")

    def put(self, sha256: str, path: Path) -> None:
        with open(path, "rb") as handle:
            self._call("upload", lambda: self._blob(sha256).upload_blob(handle, overwrite=True))

    def open(self, sha256: str, start: int = 0, length: int | None = None) -> Iterator[bytes]:
        ranged = {"offset": start, "length": length} if start or length is not None else {}
        stream = self._call("download", lambda: self._blob(sha256).download_blob(**ranged))
        yield from stream.chunks()

    def stat(self, sha256: str) -> int | None:
        from azure.core.exceptions import ResourceNotFoundError

        try:
            return self._blob(sha256).get_blob_properties().size
        except ResourceNotFoundError:
            return None
        except Exception as exc:
            raise BackendError(f"Azure stat failed: {type(exc).__name__}")

    def delete(self, sha256: str) -> None:
        from azure.core.exceptions import ResourceNotFoundError

        def remove():
            try:
                self._blob(sha256).delete_blob()
            except ResourceNotFoundError:
                pass

        self._call("delete", remove)

    def cool(self, sha256: str) -> None:
        self._call("set tier", lambda: self._blob(sha256).set_standard_blob_tier("Archive"))

    def restore(self, sha256: str) -> bool:
        properties = self._call("stat", lambda: self._blob(sha256).get_blob_properties())
        if str(properties.blob_tier) != "Archive":
            return True
        if not properties.archive_status:  # not already rehydrating
            self._call("rehydrate", lambda: self._blob(sha256).set_standard_blob_tier("Hot"))
            properties = self._call("stat", lambda: self._blob(sha256).get_blob_properties())
        return str(properties.blob_tier) != "Archive"

    def list(self) -> Iterator[tuple[str, int]]:
        prefix = "/".join(p for p in (self.prefix.strip("/"), self.tenant) if p) + "/"
        for blob in self._call("list", lambda: list(self.container.list_blobs(name_starts_with=prefix))):
            yield blob.name[len(prefix):].replace("/", ""), blob.size


def remote(kind: str, config: dict, tenant_id: str):
    if kind == "s3":
        return S3Backend(config, tenant_id)
    if kind == "azure":
        return AzureBackend(config, tenant_id)
    raise BackendError(f"unknown storage kind {kind!r}")


def endpoint_of(kind: str, config: dict, backend) -> str | None:
    """The address a customer-chosen setting makes the server connect to (None: the provider's own)."""
    url = backend.url if kind == "azure" else config.get("endpoint_url")
    return url if url and urlsplit(url).scheme else None
