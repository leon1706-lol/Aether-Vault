"""Published files of release services and public records: GitHub releases and Actions artifacts, GitLab packages and job
artifacts, Zenodo records, OpenML datasets and Kaggle datasets and models. One release, package, record version or job is one revision."""
from __future__ import annotations

import base64
import re
from collections.abc import Iterator
from typing import Any, BinaryIO, ClassVar
from urllib.parse import quote

from av_plugin_sdk.base import Source
from av_plugin_sdk.errors import Damaged, NotFound
from av_plugin_sdk.mapping import Field
from av_plugin_sdk.testing import safe_path
from av_plugin_sdk.types import Detection, FileItem, Identity, Inspection, Revision, Scope, Warn

from ..core.http import Http, stream_of

_MAX = 10_000


def _name(value: Any) -> str:
    """A file name from the service, which must not lead anywhere."""
    text = str(value)
    if not safe_path(text):
        raise Damaged(f"the service lists a file named {text[:80]!r}, which is not a usable name")
    return text


class _Releases(Source):
    PLATFORM: ClassVar[str] = ""
    API: ClassVar[str] = ""
    ADDRESS: ClassVar[re.Pattern[str]]
    TESTED = "recorded"
    LEVEL = 2
    VERSION = "1.0.0"

    target = ""
    _http: Any = None
    _found: list[tuple[Revision, list[FileItem]]] | None = None
    warnings: list[Warn]

    def _sign_in(self, secret: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {secret}"} if secret else {}

    def _client(self) -> Any:
        if self._http is None:
            connection = self.context.connection
            options = connection.options if connection else {}
            self._http = self.context.http or Http((connection.url if connection else "") or self.API,
                                                   headers=self._sign_in(connection.secret if connection else ""),
                                                   allow_private=options.get("allow_private") == "true")
        return self._http

    def _match(self, location: str) -> str | None:
        match = self.ADDRESS.fullmatch(location.rstrip("/"))
        return match[1] if match else None

    def detect(self, location: str) -> Detection | None:
        return Detection(self.PLATFORM, location) if self._match(location) else None

    def _listing(self) -> list[tuple[Revision, list[FileItem]]]:
        raise NotImplementedError

    def _all(self) -> list[tuple[Revision, list[FileItem]]]:
        if self._found is None:
            if not self.target:
                raise NotFound(f"no {self.PLATFORM} address was opened")
            self.warnings = []
            found = self._listing()
            if len({r.id for r, _ in found}) != len(found):
                raise Damaged("the service lists the same release twice")
            self._found = sorted(found, key=lambda pair: (pair[0].time, pair[0].id))
        return self._found

    def inspect(self, location: str, scope: Scope) -> Inspection:
        target = self._match(location)
        if not target:
            raise NotFound(f"{location} is not a {self.PLATFORM} address")
        self.target, self._http, self._found = target, None, None
        chosen = list(self.revisions(scope))
        files = [item for revision in chosen for item in self.files(revision.id)]
        return Inspection(self.PLATFORM, location, refs=tuple(ref for r in chosen for ref in r.refs), revisions=len(chosen),
                          files=len(files), bytes=sum(i.size for i in files), warnings=tuple(self.warnings))

    def revisions(self, scope: Scope, after: str | None = None) -> Iterator[Revision]:
        result = [r for r, _ in self._all() if not scope.since or r.time >= scope.since]
        if not scope.history:
            result = result[-1:]
        if after is not None:
            ids = [r.id for r in result]
            result = result[ids.index(after) + 1:] if after in ids else result
        return iter(result)

    def files(self, revision: str) -> Iterator[FileItem]:
        for found, items in self._all():
            if found.id == revision:
                yield from items
                return
        raise NotFound(f"the release {revision} is not there")

    def _headers(self) -> dict[str, str]:
        return {}

    def open(self, item: FileItem, offset: int = 0) -> BinaryIO:
        return stream_of(self._client(), item.key, offset, headers=self._headers())

    def _pages(self, path: str, field: str = "") -> Iterator[dict[str, Any]]:
        count = 0
        for page in self._client().pages(path, params={"per_page": 100}):
            for entry in (page.get(field) if field else page) or []:
                count += 1
                if count > _MAX:
                    raise Damaged(f"more than {_MAX} entries")
                yield entry


class GitHubSource(_Releases):
    """GitHub releases and Actions artifacts."""

    PLATFORM, API = "github", "https://api.github.com"
    ADDRESS = re.compile(r"(?:github://|https://github\.com/)([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)(?:/releases)?")
    SUMMARY = "GitHub release assets and Actions artifacts"
    CHECKED_AGAINST = ("https://docs.github.com/en/rest/releases", "2026-12-28")
    MAPPING: ClassVar[tuple[Field, ...]] = (
        Field("release assets", "files"), Field("asset SHA-256", "file.hashes"), Field("tag", "refs"),
        Field("release title and notes", "revision.message"), Field("author", "revision.author", "lossy", "account name only"),
        Field("publication date", "revision.time"), Field("target commit, workflow run, expiry", "imported_from.extra"),
        Field("source code archives", kind="not-mapped"), Field("reactions and download counts", kind="not-mapped"),
    )

    def _sign_in(self, secret: str) -> dict[str, str]:
        return {**super()._sign_in(secret), "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}

    def _headers(self) -> dict[str, str]:
        return {"Accept": "application/octet-stream"}

    def _listing(self) -> list[tuple[Revision, list[FileItem]]]:
        found = []
        for release in self._pages(f"repos/{self.target}/releases"):
            tag = str(release.get("tag_name", ""))
            if release.get("draft"):
                self.warnings.append(Warn("draft", "a draft release is left out", tag))
                continue
            files = []
            for asset in release.get("assets") or []:
                digest = str(asset.get("digest") or "")
                files.append(FileItem(_name(asset["name"]), int(asset["size"]),
                                      {"sha256": digest[7:]} if digest.startswith("sha256:") else {},
                                      key=f"repos/{self.target}/releases/assets/{int(asset['id'])}"))
            message = "\n\n".join(p for p in (str(release.get("name") or tag), str(release.get("body") or "")) if p)
            author = (release.get("author") or {}).get("login")
            extra = {"commit": release.get("target_commitish", ""), "prerelease": bool(release.get("prerelease"))}
            found.append((Revision(f"release-{int(release['id'])}", author=Identity(str(author)) if author else None,
                                   time=str(release.get("published_at") or release.get("created_at") or ""),
                                   message=message, refs=(f"tags/{tag}",), extra=extra), files))
        if self.context.setting("artifacts", False):
            found += self._artifacts()
        return found

    def _artifacts(self) -> list[tuple[Revision, list[FileItem]]]:
        runs: dict[int, list[dict[str, Any]]] = {}
        for artifact in self._pages(f"repos/{self.target}/actions/artifacts", "artifacts"):
            if artifact.get("expired"):
                self.warnings.append(Warn("expired", "an artifact has expired", str(artifact.get("name", ""))))
                continue
            runs.setdefault(int((artifact.get("workflow_run") or {}).get("id") or 0), []).append(artifact)
        found = []
        for run, artifacts in runs.items():
            files, used = [], set()
            for artifact in sorted(artifacts, key=lambda a: int(a["id"])):
                name = _name(f"{artifact['name']}.zip")
                if name in used:
                    name = _name(f"{artifact['name']}-{int(artifact['id'])}.zip")
                used.add(name)
                digest = str(artifact.get("digest") or "")
                files.append(FileItem(name, int(artifact["size_in_bytes"]),
                                      {"sha256": digest[7:]} if digest.startswith("sha256:") else {},
                                      key=f"repos/{self.target}/actions/artifacts/{int(artifact['id'])}/zip"))
            run_of = artifacts[0].get("workflow_run") or {}
            found.append((Revision(f"run-{run}", time=str(artifacts[0].get("created_at", "")),
                                   message=f"Artifacts of workflow run {run}",
                                   extra={"workflow_run": run, "commit": run_of.get("head_sha", ""),
                                          "expires": artifacts[0].get("expires_at", "")}), files))
        return found

    def open(self, item: FileItem, offset: int = 0) -> BinaryIO:
        headers = {} if item.key.endswith("/zip") else self._headers()
        return stream_of(self._client(), item.key, offset, headers=headers)


class GitLabSource(_Releases):
    """GitLab packages and job artifacts."""

    PLATFORM, API = "gitlab", "https://gitlab.com"
    ADDRESS = re.compile(r"(?:gitlab://|https://gitlab\.com/)([A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)+)")
    SUMMARY = "GitLab packages and job artifacts"
    CHECKED_AGAINST = ("https://docs.gitlab.com/api/packages/", "2026-12-28")
    MAPPING: ClassVar[tuple[Field, ...]] = (
        Field("package files and job artifact archives", "files"), Field("file SHA-256", "file.hashes"),
        Field("package name and version", "refs"), Field("creation date", "revision.time"),
        Field("job, pipeline, commit", "imported_from.extra"), Field("issues and merge requests", kind="not-mapped"),
    )

    def _sign_in(self, secret: str) -> dict[str, str]:
        return {"PRIVATE-TOKEN": secret} if secret else {}

    def _project(self) -> str:
        return f"api/v4/projects/{quote(self.target, safe='')}"

    def _listing(self) -> list[tuple[Revision, list[FileItem]]]:
        found = []
        for package in self._pages(f"{self._project()}/packages"):
            name, version, number = str(package.get("name", "")), str(package.get("version", "")), int(package["id"])
            files, used = [], set()
            for entry in self._pages(f"{self._project()}/packages/{number}/package_files"):
                path = _name(entry["file_name"])
                if path in used:
                    continue  # a re-uploaded file: GitLab serves the newest, which is listed first here
                used.add(path)
                digest = str(entry.get("file_sha256") or "")
                url = (f"{self._project()}/packages/generic/{quote(name, safe='')}/{quote(version, safe='')}/"
                       f"{quote(path, safe='')}")
                files.append(FileItem(path, int(entry["size"]), {"sha256": digest} if digest else {}, key=url))
            if str(package.get("package_type", "generic")) != "generic":
                self.warnings.append(Warn("package-type", "only generic packages can be read", f"{name} {version}"))
                continue
            found.append((Revision(f"package-{number}", time=str(package.get("created_at", "")),
                                   message=f"{name} {version}", refs=(f"tags/{name}-{version}",),
                                   extra={"package": name, "version": version}), files))
        if self.context.setting("artifacts", False):
            for job in self._pages(f"{self._project()}/jobs"):
                archive = job.get("artifacts_file") or {}
                if not archive:
                    continue
                number = int(job["id"])
                found.append((Revision(f"job-{number}", time=str(job.get("created_at", "")),
                                       message=f"Artifacts of job {job.get('name', number)}",
                                       extra={"job": number, "ref": job.get("ref", ""),
                                              "commit": (job.get("commit") or {}).get("id", "")}),
                              [FileItem(_name(archive["filename"]), int(archive["size"]),
                                        key=f"{self._project()}/jobs/{number}/artifacts")]))
        return found


class ZenodoSource(_Releases):
    """Zenodo records with their versions, licence and DOI."""

    PLATFORM, API, TESTED = "zenodo", "https://zenodo.org", "live"
    ADDRESS = re.compile(r"(?:zenodo://|https://zenodo\.org/records?/)(\d+)")
    SUMMARY = "Zenodo records, every version"
    CHECKED_AGAINST = ("https://developers.zenodo.org/", "2026-12-28")
    MAPPING: ClassVar[tuple[Field, ...]] = (
        Field("record files", "files"), Field("file MD5", "file.hashes"), Field("record version", "revision"),
        Field("title, description", "revision.message"), Field("publication date", "revision.time"),
        Field("DOI, licence, creators, keywords", "imported_from.extra"), Field("statistics and communities", kind="not-mapped"),
    )

    def _records(self) -> list[dict[str, Any]]:
        first = self._client().json(f"api/records/{self.target}")
        records, url, seen = {str(first["id"]): first}, str((first.get("links") or {}).get("versions") or ""), set()
        while url:
            if url in seen or len(records) > _MAX:
                raise Damaged("the version list never ends")
            seen.add(url)
            page = self._client().json(url)
            for record in (page.get("hits") or {}).get("hits") or []:
                records.setdefault(str(record["id"]), record)
            url = str((page.get("links") or {}).get("next") or "")
        return list(records.values())

    def _listing(self) -> list[tuple[Revision, list[FileItem]]]:
        found = []
        for record in self._records():
            number, meta = int(record["id"]), record.get("metadata") or {}
            files = []
            for entry in record.get("files") or []:
                kind, _, digest = str(entry.get("checksum", "")).partition(":")
                files.append(FileItem(_name(entry["key"]), int(entry["size"]), {kind: digest} if kind == "md5" else {},
                                      key=str((entry.get("links") or {}).get("self", ""))))
            if not files:
                self.warnings.append(Warn("restricted", "a version lists no files; it may be restricted", str(number)))
            extra = {key: value for key, value in (
                ("doi", record.get("doi")), ("version", meta.get("version")), ("license", meta.get("license")),
                ("creators", meta.get("creators")), ("keywords", meta.get("keywords"))) if value}
            message = "\n\n".join(p for p in (str(meta.get("title", "")), str(meta.get("description", ""))) if p)
            found.append((Revision(f"record-{number}", time=str(meta.get("publication_date") or record.get("created", "")),
                                   message=message, refs=(f"tags/{number}",), extra=extra), files))
        return found


class OpenMlSource(_Releases):
    """OpenML datasets."""

    PLATFORM, API, TESTED = "openml", "https://www.openml.org", "live"
    ADDRESS = re.compile(r"(?:openml://|https://www\.openml\.org/(?:d/|search\?type=data&id=))(\d+)")
    SUMMARY = "OpenML datasets"
    CHECKED_AGAINST = ("https://docs.openml.org/ecosystem/Rest/", "2026-12-28")
    MAPPING: ClassVar[tuple[Field, ...]] = (
        Field("dataset file", "files"), Field("file MD5", "file.hashes"), Field("name and description", "revision.message"),
        Field("upload date", "revision.time"), Field("version, licence, citation, target", "imported_from.extra"),
        Field("tasks and runs", kind="not-mapped"),
    )

    def _listing(self) -> list[tuple[Revision, list[FileItem]]]:
        data = self._client().json(f"api/v1/json/data/{self.target}")["data_set_description"]
        address = str(data["url"])
        answer = self._client().request("HEAD", address)
        size = int(answer.headers.get("Content-Length", -1))
        name = _name(f"{data.get('name', 'dataset')}.{str(data.get('format', 'arff')).lower()}")
        md5 = str(data.get("md5_checksum") or "")
        extra = {key: data[key] for key in ("version", "licence", "citation", "default_target_attribute", "creator")
                 if data.get(key)}
        return [(Revision(f"dataset-{self.target}", time=str(data.get("upload_date", "")),
                          message=f"{data.get('name', '')}\n\n{data.get('description', '')}".strip(),
                          refs=("heads/main",), extra=extra),
                 [FileItem(name, size, {"md5": md5} if md5 else {}, key=address)])]


class KaggleSource(_Releases):
    """Kaggle datasets and models."""

    PLATFORM, API = "kaggle", "https://www.kaggle.com/api/v1"
    ADDRESS = re.compile(r"(?:kaggle://|https://www\.kaggle\.com/)"
                         r"(datasets/[\w-]+/[\w.-]+|models/[\w-]+/[\w.-]+/[\w.-]+/[\w.-]+)")
    SUMMARY = "Kaggle datasets and models, every version"
    CHECKED_AGAINST = ("https://github.com/Kaggle/kaggle-sdk-python", "2026-12-28")
    MAPPING: ClassVar[tuple[Field, ...]] = (
        Field("files", "files"), Field("version", "revision"), Field("version notes", "revision.message"),
        Field("creator", "revision.author", "lossy", "name only"), Field("creation date", "revision.time"),
        Field("licence, title, description", "imported_from.extra"), Field("notebooks, discussions, votes", kind="not-mapped"),
    )

    def _sign_in(self, secret: str) -> dict[str, str]:
        if ":" in secret:  # the older `username:key` form of kaggle.json
            return {"Authorization": "Basic " + base64.b64encode(secret.encode()).decode()}
        return super()._sign_in(secret)

    def _files(self, listing: str, download: str, field: str, size: str, **params: Any) -> list[FileItem]:
        files, seen = [], {""}
        query = {"pageSize": 200, **params}
        while True:
            page = self._client().json(listing, params=query)
            for entry in page.get(field) or []:
                name = _name(entry["name"])
                version = f"?datasetVersionNumber={params['datasetVersionNumber']}" if params else ""
                files.append(FileItem(name, int(entry.get(size) or 0), key=f"{download}/{quote(name)}{version}"))
                if len(files) > _MAX:
                    raise Damaged(f"more than {_MAX} files")
            token = str(page.get("nextPageToken") or "")
            if not token:
                return files
            if token in seen:
                raise Damaged("the file list never ends")
            seen.add(token)
            query = {**query, "pageToken": token}

    def _listing(self) -> list[tuple[Revision, list[FileItem]]]:
        kind, _, rest = self.target.partition("/")
        return self._dataset(rest) if kind == "datasets" else self._model(rest)

    def _dataset(self, name: str) -> list[tuple[Revision, list[FileItem]]]:
        data = self._client().json(f"datasets/view/{name}")
        extra = {key: data[key] for key in ("title", "licenseName", "description") if data.get(key)}
        versions = data.get("versions") or [{"versionNumber": data.get("currentVersionNumber") or 1,
                                             "creationDate": data.get("lastUpdated")}]
        found = []
        for version in versions:
            number = int(version["versionNumber"])
            files = self._files(f"datasets/list/{name}", f"datasets/download/{name}", "datasetFiles", "totalBytes",
                                datasetVersionNumber=number)
            author = str(version.get("creatorName") or "")
            found.append((Revision(f"version-{number}", author=Identity(author, "") if author else None,
                                   time=str(version.get("creationDate") or ""), message=str(version.get("versionNotes") or ""),
                                   refs=(f"tags/v{number}",), extra=extra), files))
        return found

    def _model(self, name: str) -> list[tuple[Revision, list[FileItem]]]:
        data = self._client().json(f"models/{name}/get")
        extra = {key: data[key] for key in ("licenseName", "overview", "usage") if data.get(key)}
        found = []
        for number in range(1, int(data.get("versionNumber") or 0) + 1):
            base = f"models/{name}/{number}"
            try:
                listing = self._client().json(f"{base}/files", params={"pageSize": 1})
            except NotFound:
                self.warnings.append(Warn("version-missing", "a version was deleted", str(number)))
                continue
            dates = [str(f.get("creationDate") or "") for f in listing.get("files") or []]
            files = self._files(f"{base}/files", f"{base}/download", "files", "size")
            found.append((Revision(f"version-{number}", time=max(dates, default=""), refs=(f"tags/v{number}",),
                                   extra=extra), files))
        return found
