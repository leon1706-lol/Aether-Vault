"""Data that is not in a repository: a folder, S3 and compatible stores, Azure Blob, Google Cloud Storage, or HTTP.

Every source answers the same calls: list, read a range of one version, and (except HTTP) put or delete on condition that
the version is still the one that was seen. Credentials come from the usual places and are never kept here."""
from __future__ import annotations

import datetime
import hashlib
import ipaddress
import json
import os
import re
import socket
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote, urljoin, urlsplit

from av_server.netaddress import is_public

PAGE = 1000
MULTIPART = 64 * 1024 * 1024
MAX_HTTP_ENTRIES = 100_000
_TIMEOUT = 60
#: What a source reads from the environment. A caller in another process hands these over; they are never written down.
VARIABLES = ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN", "AWS_PROFILE", "AWS_REGION", "AWS_DEFAULT_REGION",
             "AWS_ENDPOINT_URL", "AWS_ENDPOINT_URL_S3", "AZURE_STORAGE_CONNECTION_STRING", "AZURE_STORAGE_ACCOUNT_URL",
             "STORAGE_EMULATOR_HOST", "GOOGLE_OAUTH_ACCESS_TOKEN", "AV_SOURCE_AUTHORIZATION")


class SourceError(Exception):
    """`reason`: not_found, changed, conflict, denied, unavailable, invalid, read_only or private_address."""

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason


@dataclass(frozen=True)
class Entry:
    path: str  # below the source's root, with "/"
    size: int
    version: str  # an ETag, a generation, or time and size: whatever changes when the content does
    mtime: float


@dataclass(frozen=True)
class Change:
    """One version of one object, or its deletion."""

    path: str
    version: str  # what `read_version` needs
    size: int
    mtime: float
    deleted: bool = False


def good_path(path: str) -> bool:
    """A name that can be shown as a file below a folder."""
    parts = path.split("/")
    return bool(path) and all(p not in ("", ".", "..") and "\\" not in p and "\0" not in p for p in parts)


def check_endpoint(url: str, allow_private: bool, with_credentials: bool) -> None:
    """Refuses internal addresses unless asked for, and credentials over plain HTTP to another computer."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise SourceError("invalid", f"'{url}' is not an http(s) address")
    if parts.username or parts.password:
        raise SourceError("invalid", "an address must not carry a user name or password")
    try:
        found = [str(i[4][0]) for i in socket.getaddrinfo(parts.hostname, parts.port or 443, type=socket.SOCK_STREAM)]
    except (OSError, ValueError, UnicodeError) as exc:
        raise SourceError("unavailable", f"cannot resolve '{parts.hostname}': {exc}") from exc
    loopback = all(ipaddress.ip_address(a.split("%", 1)[0]).is_loopback for a in found)
    if not allow_private and not all(is_public(a) for a in found):
        raise SourceError("private_address", f"'{parts.hostname}' is an internal address: add --allow-private if you mean it")
    if with_credentials and parts.scheme == "http" and not loopback:
        raise SourceError("invalid", "credentials are never sent over plain HTTP: use https")


def _kept(etag: Any, content_type: Any, metadata: Any, tags: Any) -> dict[str, Any]:
    found = {"etag": str(etag or "").strip('"'), "content_type": content_type, "metadata": dict(metadata or {}),
             "tags": dict(tags or {})}
    return {key: value for key, value in found.items() if value}


class Source:
    url = ""
    writable = True

    def entries(self) -> Iterator[Entry]:
        raise NotImplementedError

    def stat(self, path: str) -> Entry | None:
        """The file as it is now, or None."""
        raise NotImplementedError

    def read(self, path: str, version: str, start: int, length: int) -> bytes:
        """`length` bytes from `start` of exactly this version; `changed` when the source holds another one."""
        raise NotImplementedError

    def details(self, path: str, version: str = "") -> dict[str, Any]:
        """What the service keeps about an object besides its bytes: ETag, content type, metadata and tags."""
        return {}

    def put(self, path: str, local: Path, expected: str | None) -> str:
        """Writes `local` as `path` and returns its version. `expected` is the version it replaces, None: must be new."""
        raise NotImplementedError

    def delete(self, path: str, expected: str) -> None:
        raise NotImplementedError

    def history(self) -> Iterator[Change]:
        """Every version of every object the store still has, deletions included, in no particular order."""
        raise SourceError("invalid", f"{self.url} keeps no earlier versions that can be listed")

    def read_version(self, path: str, version: str, start: int, length: int) -> bytes:
        """`length` bytes from `start` of one entry of `history()`."""
        raise SourceError("invalid", f"{self.url} keeps no earlier versions that can be listed")


class FolderSource(Source):
    """A local or network folder. Links are not followed."""

    def __init__(self, root: str) -> None:
        self.root = Path(root).resolve()
        self.url = str(self.root)
        if not self.root.is_dir():
            raise SourceError("not_found", f"{root} is not a folder")

    def _file(self, path: str) -> Path:
        if not good_path(path):
            raise SourceError("invalid", f"{path!r} is not a file name below the folder")
        return self.root.joinpath(*path.split("/"))

    @staticmethod
    def _version(found: os.stat_result) -> str:
        return f"{found.st_mtime_ns}-{found.st_size}"

    def entries(self) -> Iterator[Entry]:
        waiting = [("", self.root)]
        while waiting:
            prefix, folder = waiting.pop()
            with os.scandir(folder) as found:
                for item in found:
                    if item.is_dir(follow_symlinks=False):
                        waiting.append((f"{prefix}{item.name}/", Path(item.path)))
                    elif item.is_file(follow_symlinks=False):
                        info = item.stat(follow_symlinks=False)
                        yield Entry(prefix + item.name, info.st_size, self._version(info), info.st_mtime)

    def _current(self, target: Path) -> str | None:
        try:
            if target.is_symlink():
                raise SourceError("denied", f"{target.name} is a link")
            return self._version(target.stat())
        except FileNotFoundError:
            return None

    def stat(self, path: str) -> Entry | None:
        target = self._file(path)
        try:
            found = target.stat()
        except FileNotFoundError:
            return None
        return Entry(path, found.st_size, self._version(found), found.st_mtime)

    def read(self, path: str, version: str, start: int, length: int) -> bytes:
        target = self._file(path)
        if self._current(target) != version:
            raise SourceError("changed", f"{path} changed in the source")
        with open(target, "rb") as handle:
            handle.seek(start)
            data = handle.read(length)
        if self._current(target) != version:
            raise SourceError("changed", f"{path} changed while it was read")
        return data

    def put(self, path: str, local: Path, expected: str | None) -> str:
        target = self._file(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        part = target.with_name(f".{target.name}.av-part-{os.getpid()}")
        try:
            with open(local, "rb") as source, open(part, "wb") as out:
                for block in iter(lambda: source.read(1 << 20), b""):
                    out.write(block)
                out.flush()
                os.fsync(out.fileno())
            if self._current(target) != expected:  # checked as late as possible; a folder has no conditional write
                raise SourceError("conflict", f"{path} was changed by someone else")
            os.replace(part, target)
        finally:
            part.unlink(missing_ok=True)
        return self._version(target.stat())

    def delete(self, path: str, expected: str) -> None:
        target = self._file(path)
        current = self._current(target)
        if current is None:
            return
        if current != expected:
            raise SourceError("conflict", f"{path} was changed by someone else")
        target.unlink()


class S3Source(Source):
    def __init__(self, bucket: str, prefix: str, allow_private: bool = False, env: Mapping[str, str] | None = None) -> None:
        env = os.environ if env is None else env
        try:
            import boto3
            from botocore import UNSIGNED
            from botocore.config import Config
        except ImportError:
            raise SourceError("invalid", "S3 needs: pip install aether-vault[s3]") from None
        self.bucket, self.prefix = bucket, prefix.strip("/") + "/" if prefix.strip("/") else ""
        self.url = f"s3://{bucket}/{self.prefix}"
        session = boto3.session.Session(
            aws_access_key_id=env.get("AWS_ACCESS_KEY_ID"), aws_secret_access_key=env.get("AWS_SECRET_ACCESS_KEY"),
            aws_session_token=env.get("AWS_SESSION_TOKEN"), profile_name=env.get("AWS_PROFILE"),
            region_name=env.get("AWS_REGION") or env.get("AWS_DEFAULT_REGION"))
        signed = session.get_credentials() is not None
        endpoint = env.get("AWS_ENDPOINT_URL_S3") or env.get("AWS_ENDPOINT_URL")
        if endpoint:
            check_endpoint(endpoint, allow_private, signed)
        config = Config(retries={"max_attempts": 3}, **({} if signed else {"signature_version": UNSIGNED}),
                        **({"s3": {"addressing_style": "path"}} if endpoint else {}))
        self.client = session.client("s3", endpoint_url=endpoint or None, config=config)

    def _call(self, name: str, **kwargs: Any) -> Any:
        from botocore.exceptions import BotoCoreError, ClientError

        try:
            return getattr(self.client, name)(**kwargs)
        except ClientError as exc:
            code = str(exc.response.get("Error", {}).get("Code", ""))
            status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
            if status == 412 or code in ("PreconditionFailed", "ConditionalRequestConflict"):
                raise SourceError("changed", "the object changed in the bucket") from exc
            if status == 404 or code in ("404", "NoSuchKey", "NoSuchBucket", "NotFound"):
                raise SourceError("not_found", f"not in the bucket: {code}") from exc
            if status in (401, 403):
                raise SourceError("denied", f"the bucket refused: {code}") from exc
            raise SourceError("unavailable", f"S3 {name} failed: {code}") from exc
        except (BotoCoreError, OSError) as exc:
            raise SourceError("unavailable", f"S3 {name} failed: {type(exc).__name__}") from exc

    def entries(self) -> Iterator[Entry]:
        token: dict[str, str] = {}
        while True:
            page = self._call("list_objects_v2", Bucket=self.bucket, Prefix=self.prefix, MaxKeys=PAGE, **token)
            for item in page.get("Contents", []):
                path = item["Key"][len(self.prefix):]
                if good_path(path):
                    yield Entry(path, item["Size"], item["ETag"], item["LastModified"].timestamp())
            if not page.get("IsTruncated"):
                return
            token = {"ContinuationToken": page["NextContinuationToken"]}

    def stat(self, path: str) -> Entry | None:
        try:
            head = self._call("head_object", Bucket=self.bucket, Key=self.prefix + path)
        except SourceError as error:
            if error.reason == "not_found":
                return None
            raise
        return Entry(path, head["ContentLength"], head["ETag"], head["LastModified"].timestamp())

    def details(self, path: str, version: str = "") -> dict[str, Any]:
        which = {"Bucket": self.bucket, "Key": self.prefix + path, **({"VersionId": version} if version else {})}
        head = self._call("head_object", **which)
        try:
            tags = {t["Key"]: t["Value"] for t in self._call("get_object_tagging", **which).get("TagSet", [])}
        except SourceError:  # many S3-like services have no tags, and reading them is a separate permission
            tags = {}
        return _kept(head["ETag"], head.get("ContentType"), head.get("Metadata"), tags)

    def read(self, path: str, version: str, start: int, length: int) -> bytes:
        if length <= 0:
            return b""
        match = {"IfMatch": version} if version else {}  # "" reads whatever is there now; the caller checks the content
        found = self._call("get_object", Bucket=self.bucket, Key=self.prefix + path,
                           Range=f"bytes={start}-{start + length - 1}", **match)
        with found["Body"] as body:
            return bytes(body.read())

    def history(self) -> Iterator[Change]:
        markers: dict[str, str] = {}
        while True:
            page = self._call("list_object_versions", Bucket=self.bucket, Prefix=self.prefix, MaxKeys=PAGE, **markers)
            for field, deleted in (("Versions", False), ("DeleteMarkers", True)):
                for item in page.get(field, []):
                    path = item["Key"][len(self.prefix):]
                    if good_path(path):
                        yield Change(path, item["VersionId"], item.get("Size", 0), item["LastModified"].timestamp(), deleted)
            if not page.get("IsTruncated"):
                return
            following = {"KeyMarker": page["NextKeyMarker"]}
            if page.get("NextVersionIdMarker"):
                following["VersionIdMarker"] = page["NextVersionIdMarker"]
            if following == markers:
                raise SourceError("unavailable", "the version list never ends: the service repeats one page")
            markers = following

    def read_version(self, path: str, version: str, start: int, length: int) -> bytes:
        if length <= 0:
            return b""
        found = self._call("get_object", Bucket=self.bucket, Key=self.prefix + path, VersionId=version,
                           Range=f"bytes={start}-{start + length - 1}")
        with found["Body"] as body:
            return bytes(body.read())

    def put(self, path: str, local: Path, expected: str | None) -> str:
        key, size = self.prefix + path, local.stat().st_size
        condition = {"IfNoneMatch": "*"} if expected is None else {"IfMatch": expected}
        try:
            if size <= MULTIPART:
                with open(local, "rb") as handle:
                    return str(self._call("put_object", Bucket=self.bucket, Key=key, Body=handle, **condition)["ETag"])
            upload = self._call("create_multipart_upload", Bucket=self.bucket, Key=key)["UploadId"]
            try:
                parts = []
                with open(local, "rb") as handle:
                    for number, block in enumerate(iter(lambda: handle.read(MULTIPART), b""), 1):
                        sent = self._call("upload_part", Bucket=self.bucket, Key=key, UploadId=upload, PartNumber=number,
                                          Body=block)
                        parts.append({"PartNumber": number, "ETag": sent["ETag"]})
                return str(self._call("complete_multipart_upload", Bucket=self.bucket, Key=key, UploadId=upload,
                                      MultipartUpload={"Parts": parts}, **condition)["ETag"])
            except SourceError:
                self._call("abort_multipart_upload", Bucket=self.bucket, Key=key, UploadId=upload)
                raise
        except SourceError as error:
            if error.reason in ("changed", "not_found"):
                raise SourceError("conflict", f"{path} was changed by someone else") from error
            raise

    def delete(self, path: str, expected: str) -> None:
        try:
            head = self._call("head_object", Bucket=self.bucket, Key=self.prefix + path)
        except SourceError as error:
            if error.reason == "not_found":
                return
            raise
        if head["ETag"] != expected:
            raise SourceError("conflict", f"{path} was changed by someone else")
        self._call("delete_object", Bucket=self.bucket, Key=self.prefix + path)


class AzureSource(Source):
    def __init__(self, container: str, prefix: str, allow_private: bool = False, env: Mapping[str, str] | None = None) -> None:
        env = os.environ if env is None else env
        try:
            from azure.storage.blob import BlobServiceClient
        except ImportError:
            raise SourceError("invalid", "Azure needs: pip install aether-vault[azure]") from None
        connection, account = env.get("AZURE_STORAGE_CONNECTION_STRING"), env.get("AZURE_STORAGE_ACCOUNT_URL")
        try:
            if connection:
                service = BlobServiceClient.from_connection_string(connection)
            elif account:
                service = BlobServiceClient(account)
            else:
                raise SourceError("invalid", "set AZURE_STORAGE_CONNECTION_STRING or AZURE_STORAGE_ACCOUNT_URL")
        except ValueError as exc:
            raise SourceError("invalid", "not a valid Azure connection string") from exc
        check_endpoint(service.url, allow_private, bool(connection))
        self.prefix = prefix.strip("/") + "/" if prefix.strip("/") else ""
        self.url = f"az://{container}/{self.prefix}"
        self.container = service.get_container_client(container)

    @staticmethod
    def _bare(etag: str) -> str:
        """A listing gives the ETag without quotes, every other answer with them."""
        return str(etag).strip('"')

    def _call(self, what: str, action: Any) -> Any:
        from azure.core.exceptions import (AzureError, ClientAuthenticationError, ResourceExistsError,
                                           ResourceModifiedError, ResourceNotFoundError)

        try:
            return action()
        except (ResourceModifiedError, ResourceExistsError) as exc:
            raise SourceError("changed", "the blob changed in the container") from exc
        except ResourceNotFoundError as exc:
            raise SourceError("not_found", f"Azure {what}: not found") from exc
        except ClientAuthenticationError as exc:
            raise SourceError("denied", f"Azure {what}: refused") from exc
        except (AzureError, OSError) as exc:
            raise SourceError("unavailable", f"Azure {what} failed: {type(exc).__name__}") from exc

    def entries(self) -> Iterator[Entry]:
        pages = self._call("list", lambda: self.container.list_blobs(name_starts_with=self.prefix, results_per_page=PAGE).by_page())
        while True:
            page = self._call("list", lambda: list(next(pages, [])))
            if not page:
                return
            for blob in page:
                path = blob.name[len(self.prefix):]
                if good_path(path):
                    yield Entry(path, blob.size, self._bare(blob.etag), blob.last_modified.timestamp())

    def history(self) -> Iterator[Change]:
        pages = self._call("list", lambda: self.container.list_blobs(
            name_starts_with=self.prefix, include=["versions"], results_per_page=PAGE).by_page())
        current: dict[str, bool] = {}
        newest: dict[str, float] = {}
        while True:
            page = self._call("list", lambda: list(next(pages, [])))
            if not page:
                break
            for blob in page:
                path = blob.name[len(self.prefix):]
                if good_path(path) and blob.version_id:
                    stamp = blob.last_modified.timestamp()
                    current[path] = current.get(path, False) or bool(blob.is_current_version)
                    newest[path] = max(newest.get(path, 0.0), stamp)
                    yield Change(path, blob.version_id, blob.size, stamp)
        for path, is_current in current.items():
            if not is_current:  # deleted: Azure keeps the versions and names none as current
                yield Change(path, "", 0, newest[path] + 0.000001, True)

    def read_version(self, path: str, version: str, start: int, length: int) -> bytes:
        if length <= 0:
            return b""
        blob = self.container.get_blob_client(self.prefix + path)
        return bytes(self._call("download", lambda: blob.download_blob(offset=start, length=length,
                                                                       version_id=version).readall()))

    def stat(self, path: str) -> Entry | None:
        blob = self.container.get_blob_client(self.prefix + path)
        try:
            found = self._call("stat", blob.get_blob_properties)
        except SourceError as error:
            if error.reason == "not_found":
                return None
            raise
        return Entry(path, found.size, self._bare(found.etag), found.last_modified.timestamp())

    def details(self, path: str, version: str = "") -> dict[str, Any]:
        blob = self.container.get_blob_client(self.prefix + path)
        which = {"version_id": version} if version else {}
        found = self._call("stat", lambda: blob.get_blob_properties(**which))
        try:
            tags = self._call("tags", lambda: blob.get_blob_tags(**which))
        except SourceError:  # reading tags is a separate permission
            tags = {}
        return _kept(found.etag, found.content_settings.content_type, found.metadata, tags)

    def read(self, path: str, version: str, start: int, length: int) -> bytes:
        from azure.core import MatchConditions

        if length <= 0:
            return b""
        blob = self.container.get_blob_client(self.prefix + path)
        return bytes(self._call("download", lambda: blob.download_blob(
            offset=start, length=length, etag=f'"{version}"', match_condition=MatchConditions.IfNotModified).readall()))

    def put(self, path: str, local: Path, expected: str | None) -> str:
        from azure.core import MatchConditions

        blob = self.container.get_blob_client(self.prefix + path)
        condition: dict[str, Any] = ({"overwrite": False} if expected is None else
                                     {"overwrite": True, "etag": f'"{expected}"', "match_condition": MatchConditions.IfNotModified})
        try:
            with open(local, "rb") as handle:
                return self._bare(self._call("upload", lambda: blob.upload_blob(handle, **condition))["etag"])
        except SourceError as error:
            if error.reason in ("changed", "not_found"):
                raise SourceError("conflict", f"{path} was changed by someone else") from error
            raise

    def delete(self, path: str, expected: str) -> None:
        from azure.core import MatchConditions

        blob = self.container.get_blob_client(self.prefix + path)
        try:
            self._call("delete", lambda: blob.delete_blob(etag=f'"{expected}"', match_condition=MatchConditions.IfNotModified))
        except SourceError as error:
            if error.reason == "changed" and self.stat(path) is not None:  # a gone blob can also answer "condition not met"
                raise SourceError("conflict", f"{path} was changed by someone else") from error
            if error.reason not in ("not_found", "changed"):
                raise


def _http_answer(method: str, url: str, **kwargs: Any) -> Any:
    import requests

    try:
        answer = requests.request(method, url, timeout=_TIMEOUT, allow_redirects=False, **kwargs)
    except requests.RequestException as exc:
        raise SourceError("unavailable", f"cannot reach the source: {type(exc).__name__}") from exc
    code = answer.status_code
    if code in (404, 410):
        raise SourceError("not_found", "not found in the source")
    if code in (401, 403):
        raise SourceError("denied", "the source refused")
    if code == 412:
        raise SourceError("changed", "the source holds another version")
    if code >= 300:
        raise SourceError("unavailable", f"the source answered {code}" + (" (redirects are not followed)" if code < 400 else ""))
    return answer


class GcsSource(Source):
    """Google Cloud Storage through its JSON API."""

    def __init__(self, bucket: str, prefix: str, allow_private: bool = False, env: Mapping[str, str] | None = None) -> None:
        env = os.environ if env is None else env
        emulator = env.get("STORAGE_EMULATOR_HOST")
        self.api = (emulator if emulator and "://" in emulator else f"http://{emulator}") if emulator else \
            "https://storage.googleapis.com"
        self.token = env.get("GOOGLE_OAUTH_ACCESS_TOKEN") or (None if emulator else self._default_token())
        check_endpoint(self.api, allow_private, self.token is not None)
        self.bucket, self.prefix = bucket, prefix.strip("/") + "/" if prefix.strip("/") else ""
        self.url = f"gs://{bucket}/{self.prefix}"

    @staticmethod
    def _default_token() -> str | None:
        try:
            import google.auth  # type: ignore[import-not-found]
            from google.auth.transport.requests import Request  # type: ignore[import-not-found]
        except ImportError:
            return None
        try:
            credentials, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/devstorage.read_write"])
            credentials.refresh(Request())
        except Exception:
            return None  # a public bucket needs none
        return str(credentials.token)

    def _ask(self, method: str, path: str, **kwargs: Any) -> Any:
        headers = {**kwargs.pop("headers", {}), **({"Authorization": f"Bearer {self.token}"} if self.token else {})}
        return _http_answer(method, self.api + path, headers=headers, **kwargs)

    def _object(self, path: str) -> str:
        return f"/storage/v1/b/{quote(self.bucket, safe='')}/o/{quote(self.prefix + path, safe='')}"

    def entries(self) -> Iterator[Entry]:
        params: dict[str, Any] = {"prefix": self.prefix, "maxResults": PAGE}
        while True:
            page = self._ask("GET", f"/storage/v1/b/{quote(self.bucket, safe='')}/o", params=params).json()
            for item in page.get("items", []):
                path = item["name"][len(self.prefix):]
                if good_path(path):
                    yield self._entry(path, item)
            if not page.get("nextPageToken"):
                return
            params = {**params, "pageToken": page["nextPageToken"]}

    def history(self) -> Iterator[Change]:
        params: dict[str, Any] = {"prefix": self.prefix, "maxResults": PAGE, "versions": "true"}
        live: dict[str, bool] = {}
        gone: dict[str, float] = {}
        while True:
            page = self._ask("GET", f"/storage/v1/b/{quote(self.bucket, safe='')}/o", params=params).json()
            for item in page.get("items", []):
                path = item["name"][len(self.prefix):]
                if not good_path(path):
                    continue
                entry = self._entry(path, item)
                removed = str(item.get("timeDeleted", "")).replace("Z", "+00:00")
                live[path] = live.get(path, False) or not removed
                if removed:
                    gone[path] = max(gone.get(path, 0.0), datetime.datetime.fromisoformat(removed).timestamp())
                yield Change(path, entry.version, entry.size, entry.mtime)
            token = page.get("nextPageToken")
            if not token:
                break
            if token == params.get("pageToken"):
                raise SourceError("unavailable", "the version list never ends: the service repeats one page")
            params = {**params, "pageToken": token}
        for path, alive in live.items():
            if not alive:
                yield Change(path, "", 0, gone[path], True)

    def read_version(self, path: str, version: str, start: int, length: int) -> bytes:
        if length <= 0:
            return b""
        answer = self._ask("GET", self._object(path), params={"alt": "media", "generation": version},
                           headers={"Range": f"bytes={start}-{start + length - 1}"})
        data = bytes(answer.content)
        return data if answer.status_code == 206 else data[start:start + length]

    @staticmethod
    def _entry(path: str, item: Mapping[str, Any]) -> Entry:
        stamp = str(item.get("updated", "")).replace("Z", "+00:00")
        return Entry(path, int(item["size"]), str(item["generation"]),
                     datetime.datetime.fromisoformat(stamp).timestamp() if stamp else 0.0)

    def stat(self, path: str) -> Entry | None:
        try:
            return self._entry(path, self._ask("GET", self._object(path)).json())
        except SourceError as error:
            if error.reason == "not_found":
                return None
            raise

    def details(self, path: str, version: str = "") -> dict[str, Any]:
        item = self._ask("GET", self._object(path), params={"generation": version} if version else {}).json()
        return _kept(item.get("etag"), item.get("contentType"), item.get("metadata"), {})

    def read(self, path: str, version: str, start: int, length: int) -> bytes:
        if length <= 0:
            return b""
        answer = self._ask("GET", self._object(path), params={"alt": "media", "ifGenerationMatch": version},
                           headers={"Range": f"bytes={start}-{start + length - 1}"})
        if answer.headers.get("x-goog-generation", version) != version:  # not every server honours the condition on reads
            raise SourceError("changed", f"{path} changed in the source")
        data = bytes(answer.content)
        return data if answer.status_code == 206 else data[start:start + length]

    def put(self, path: str, local: Path, expected: str | None) -> str:
        try:
            with open(local, "rb") as handle:
                answer = self._ask("POST", f"/upload/storage/v1/b/{quote(self.bucket, safe='')}/o",
                                   params={"uploadType": "media", "name": self.prefix + path,
                                           "ifGenerationMatch": expected or "0"},
                                   data=handle if local.stat().st_size else b"",
                                   headers={"Content-Type": "application/octet-stream"})
        except SourceError as error:
            if error.reason in ("changed", "not_found"):
                raise SourceError("conflict", f"{path} was changed by someone else") from error
            raise
        return str(answer.json()["generation"])

    def delete(self, path: str, expected: str) -> None:
        current = self.stat(path)  # looked at first for servers that ignore the condition; the condition closes the gap
        if current is None:
            return
        if current.version != expected:
            raise SourceError("conflict", f"{path} was changed by someone else")
        try:
            self._ask("DELETE", self._object(path), params={"ifGenerationMatch": expected})
        except SourceError as error:
            if error.reason == "changed":
                raise SourceError("conflict", f"{path} was changed by someone else") from error
            if error.reason != "not_found":
                raise


class _Links(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.found: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        href = dict(attrs).get("href") if tag == "a" else None
        if href:
            self.found.append(href)


class HttpSource(Source):
    """One file, or a folder whose server lists it (nginx JSON autoindex or an HTML index). Read only."""

    writable = False

    def __init__(self, url: str, allow_private: bool = False, env: Mapping[str, str] | None = None) -> None:
        env = os.environ if env is None else env
        self.headers = {"Authorization": env["AV_SOURCE_AUTHORIZATION"]} if env.get("AV_SOURCE_AUTHORIZATION") else {}
        check_endpoint(url, allow_private, bool(self.headers))
        self.url = url
        self.base = url if url.endswith("/") else url.rsplit("/", 1)[0] + "/"
        self.single = None if url.endswith("/") else unquote(url.rsplit("/", 1)[1].split("?", 1)[0])

    def _address(self, path: str) -> str:
        return self.url if self.single is not None else self.base + quote(path)

    @staticmethod
    def _version_of(headers: Any, size: int) -> tuple[str, float]:
        modified = headers.get("Last-Modified")
        try:
            stamp = parsedate_to_datetime(modified).timestamp() if modified else 0.0
        except (TypeError, ValueError):
            stamp = 0.0
        return headers.get("ETag") or f"{modified}-{size}", stamp

    def stat(self, path: str) -> Entry | None:
        try:
            return self._head(path)
        except SourceError as error:
            if error.reason == "not_found":
                return None
            raise

    def _head(self, path: str) -> Entry:
        answer = _http_answer("HEAD", self._address(path), headers={**self.headers, "Accept-Encoding": "identity"})
        length = answer.headers.get("Content-Length")
        if length is None:
            raise SourceError("invalid", f"the server does not say how large {path} is")
        version, stamp = self._version_of(answer.headers, int(length))
        return Entry(path, int(length), version, stamp)

    def entries(self) -> Iterator[Entry]:
        if self.single is not None:
            yield self._head(self.single)
            return
        waiting, seen = [""], 0
        while waiting:
            folder = waiting.pop()
            answer = _http_answer("GET", self.base + quote(folder), headers=self.headers)
            for name, is_folder in self._listed(answer, self.base + quote(folder)):
                path = folder + name
                if not good_path(path):
                    continue
                seen += 1
                if seen > MAX_HTTP_ENTRIES:
                    raise SourceError("invalid", f"the listing holds more than {MAX_HTTP_ENTRIES} entries")
                if is_folder:
                    waiting.append(path + "/")
                else:
                    yield self._head(path)

    @staticmethod
    def _listed(answer: Any, address: str) -> list[tuple[str, bool]]:
        try:
            items = json.loads(answer.content)
            return [(str(i["name"]), i.get("type") == "directory") for i in items]
        except (ValueError, KeyError, TypeError, RecursionError):
            pass
        parser = _Links()
        try:
            parser.feed(answer.content.decode("utf-8", "replace"))
        except AssertionError as exc:  # how html.parser refuses a broken declaration
            raise SourceError("invalid", f"the listing at {address} is not readable HTML: {exc}")
        found = []
        for href in parser.found:
            try:
                full = urljoin(address, href)
            except ValueError:  # not a link at all, e.g. a broken IPv6 address
                continue
            rest = full[len(address):] if full.startswith(address) else ""
            if rest and not re.search(r"[?#]", rest) and rest.rstrip("/").count("/") == 0:
                found.append((unquote(rest.rstrip("/")), rest.endswith("/")))
        return found

    def details(self, path: str, version: str = "") -> dict[str, Any]:
        headers = _http_answer("HEAD", self._address(path), headers=self.headers).headers
        return _kept(headers.get("ETag"), headers.get("Content-Type"), None, {})

    def read(self, path: str, version: str, start: int, length: int) -> bytes:
        if length <= 0:
            return b""
        headers = {**self.headers, "Accept-Encoding": "identity", "Range": f"bytes={start}-{start + length - 1}"}
        if version.startswith('"'):
            headers["If-Match"] = version
        answer = _http_answer("GET", self._address(path), headers=headers)
        total = answer.headers.get("Content-Range", "").rpartition("/")[2]
        size = int(total) if total.isdigit() else len(answer.content)
        if self._version_of(answer.headers, size)[0] != version:
            raise SourceError("changed", f"{path} changed in the source")
        data = bytes(answer.content)
        return data if answer.status_code == 206 else data[start:start + length]

    def put(self, path: str, local: Path, expected: str | None) -> str:
        raise SourceError("read_only", "an HTTP source can only be read")

    def delete(self, path: str, expected: str) -> None:
        raise SourceError("read_only", "an HTTP source can only be read")


def open_source(url: str, allow_private: bool = False, env: Mapping[str, str] | None = None) -> Source:
    """The source a URL or a folder path names."""
    scheme, separator, rest = url.partition("://")
    if not separator:
        return FolderSource(url)
    if scheme in ("s3", "az", "gs"):
        bucket, _, prefix = rest.partition("/")
        if not bucket or (prefix.strip("/") and not good_path(prefix.strip("/"))):
            raise SourceError("invalid", f"'{url}' needs the form {scheme}://NAME/PREFIX")
        kind = {"s3": S3Source, "az": AzureSource, "gs": GcsSource}[scheme]
        return kind(bucket, prefix, allow_private, env)  # type: ignore[abstract]
    if scheme in ("http", "https"):
        return HttpSource(url, allow_private, env)
    if scheme in ("hf", "lakefs", "oci", "ollama"):
        from av_integrations.mount_source import AdapterSource

        return AdapterSource(url, allow_private, env)
    raise SourceError("invalid", f"unknown source '{scheme}://': s3://, az://, gs://, https://, hf://, lakefs://, "
                                 "oci://, ollama:// or a folder")


def fingerprint(url: str) -> str:
    """A stable folder name for what is cached of one source."""
    return hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]
