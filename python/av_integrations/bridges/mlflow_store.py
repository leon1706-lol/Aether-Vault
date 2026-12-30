"""MLflow keeps its runs; their artifacts are stored in AV. Registered as the artifact store of `avmlflow:` addresses
(`avmlflow:///path/to/the/av/repository`). Each call that logs is one commit on `bridge-mlflow`."""
from __future__ import annotations

import os
import posixpath
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

from mlflow.entities import FileInfo
from mlflow.store.artifact.artifact_repo import ArtifactRepository

from av_plugin_sdk.testing import safe_path

from .store import BridgeError, Store


def split_uri(uri: str) -> tuple[Path, str]:
    """The AV repository an `avmlflow:` address names and the path below it."""
    parts = urlsplit(uri)
    if parts.scheme != "avmlflow" or parts.netloc:
        raise BridgeError(f"'{uri}' is not an avmlflow:///path address")
    text = unquote(parts.path)
    if len(text) > 2 and text[2] == ":":
        text = text[1:]
    path = Path(text)
    for root in (path, *path.parents):
        if (root / ".av").is_dir():
            return root, path.relative_to(root).as_posix() if path != root else ""
    raise BridgeError(f"there is no AV repository at {text}; run `av bridge setup mlflow`")


def _join(*parts: str | None) -> str:
    name = posixpath.join(*[p for p in parts if p] or [""])
    if name and not safe_path(name):
        raise BridgeError(f"'{name}' is not a path inside the store")
    return name


class AvArtifactRepository(ArtifactRepository):
    def __init__(self, artifact_uri: str, *args: Any, **kwargs: Any) -> None:
        super().__init__(artifact_uri, *args, **kwargs)
        root, self.prefix = split_uri(artifact_uri)
        self.store = Store(root, "mlflow")

    def log_artifact(self, local_file: str, artifact_path: str | None = None) -> None:
        source = Path(local_file)
        self.store.put({_join(self.prefix, artifact_path, source.name): source})

    def log_artifacts(self, local_dir: str, artifact_path: str | None = None) -> None:
        top = Path(local_dir)
        files = {}
        for folder, _, names in os.walk(top):
            for name in sorted(names):
                source = Path(folder, name)
                files[_join(self.prefix, artifact_path, source.relative_to(top).as_posix())] = source
        self.store.put(files)

    def list_artifacts(self, path: str | None = None) -> list[Any]:
        below = _join(self.prefix, path)
        start = below + "/" if below else ""
        found: dict[str, Any] = {}
        for name, entry in self.store.entries().items():
            if name.startswith(start):
                head, _, rest = name[len(start):].partition("/")
                shown = posixpath.join(path, head) if path else head
                found[head] = FileInfo(shown, bool(rest), None if rest else int(entry.get("size", 0)))
        return [found[key] for key in sorted(found)]

    def _download_file(self, remote_file_path: str, local_path: str) -> None:
        self.store.write(_join(self.prefix, remote_file_path), Path(local_path))
