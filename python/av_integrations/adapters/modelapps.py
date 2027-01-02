"""Models kept by local apps: Ollama, LM Studio, ComfyUI and the download folders of torch hub and Keras. Read from their folders, never written."""
from __future__ import annotations

import dataclasses
import os
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any, BinaryIO, ClassVar

from av_engine import gguf_header
from av_plugin_sdk.base import Source
from av_plugin_sdk.errors import Damaged, NotFound
from av_plugin_sdk.mapping import Field
from av_plugin_sdk.types import Detection, FileItem, Inspection, Revision, Scope, Warn

from ..core.limits import load_json
from .folder import FolderSource

_DIGEST = re.compile(r"sha256[:-]([0-9a-f]{64})")
# the layer types of an Ollama manifest and the file each becomes
_LAYERS = {"model": "model.gguf", "adapter": "adapter.gguf", "projector": "projector.gguf", "template": "template.txt",
           "system": "system.txt", "params": "params.json", "license": "license.txt", "messages": "messages.json"}
# Ollama 0.40 writes both: links into `blobs` below `manifests-v2`, and copies below `manifests` for older versions
_MANIFESTS = ("manifests-v2", "manifests")
_DEFAULT_HOSTS = ("registry.ollama.ai", "ollama.com")
_HEADER = 32 * 1024 * 1024
_HASH_PREFIX = re.compile(r"-([0-9a-f]{8,64})\.(?:pth?|pt)$")
_JSON = 16 * 1024 * 1024


def _small(path: Path) -> bytes:
    with open(path, "rb") as handle:
        return handle.read(_JSON + 1)


class OllamaSource(Source):
    """Ollama's local models."""

    VERSION = "1.0.0"
    LEVEL = 2
    TESTED = "real"
    SUMMARY = "Ollama's model store"
    CHECKED_AGAINST = ("https://github.com/ollama/ollama/blob/main/manifest/paths.go", "2026-12-29")
    MAPPING: ClassVar[tuple[Field, ...]] = (
        Field("model, adapter and projector weights", "files"), Field("template, system prompt, parameters, licence", "files"),
        Field("name and tag", "refs"), Field("blob digests", "file.hashes"), Field("manifest", "file"),
        Field("usage statistics", kind="not-mapped"),
    )

    root: Path | None = None

    def detect(self, location: str) -> Detection | None:
        root = Path(location)
        found = (root / "blobs").is_dir() and any((root / name).is_dir() for name in _MANIFESTS)
        return Detection("ollama", str(root.resolve())) if found else None

    def _root(self) -> Path:
        if self.root is None or not self.detect(str(self.root)):
            raise NotFound(f"{self.root} is not an Ollama model store (it has `manifests` and `blobs`)")
        return self.root

    def _models(self, scope: Scope) -> list[tuple[str, Path]]:
        """`(name:tag, manifest file)`, sorted. The default registry and its `library` are left out of names."""
        found: dict[str, Path] = {}
        for folder in _MANIFESTS:
            top = self._root() / folder
            for path in sorted(top.rglob("*")):
                if not path.is_file() or path.name.startswith("."):
                    continue
                parts = list(path.relative_to(top).parts)
                if len(parts) < 3:
                    continue
                if parts[0] in _DEFAULT_HOSTS:
                    parts = parts[2:] if parts[1] == "library" else parts[1:]
                name = f"{'/'.join(parts[:-1])}:{parts[-1]}".replace("%3A", ":")  # a port in a host name
                if not scope.select or any(Path(name).match(p) for p in scope.select):
                    found.setdefault(name, path)
        return sorted(found.items())

    def _blob(self, digest: str) -> Path | None:
        match = _DIGEST.fullmatch(digest)
        if not match:
            raise Damaged(f"a manifest names {digest[:40]!r}, which is not a digest")
        path = self._root() / "blobs" / f"sha256-{match[1]}"
        return path if path.is_file() and not path.is_symlink() else None

    def _layers(self, manifest: Path) -> list[tuple[str, str, int]]:
        """`(file name, digest, size)` of one manifest."""
        body = self._manifest(manifest)
        if "manifests" not in body:
            return self._entries(body)
        # a list of manifests, one for each engine that can run the model: each gets a folder
        found: list[tuple[str, str, int]] = []
        for number, child in enumerate(body.get("manifests") or [], 1):
            digest = str(child.get("digest", ""))
            if not child.get("layers"):
                blob = self._blob(digest)
                if blob is None:
                    found.append((f"manifest-{number}.json", digest, 0))  # reported as missing
                    continue
                child = {**self._manifest(blob), "runner": child.get("runner", "")}
            folder = re.sub(r"[^a-z0-9]", "", str(child.get("runner", "")).lower()) or f"variant-{number}"
            found += [(f"{folder}/{name}", inner, size) for name, inner, size in self._entries(child)]
        return found

    def _manifest(self, path: Path) -> dict[str, Any]:
        body = load_json(_small(path))
        if not isinstance(body, dict):
            raise Damaged(f"the manifest {path.name} is not a JSON object")
        return body

    def _entries(self, body: dict[str, Any]) -> list[tuple[str, str, int]]:
        entries = [("config.json", body["config"])] if body.get("config") else []
        used: dict[str, int] = {}
        for layer in body.get("layers") or []:
            kind = str(layer.get("mediaType", "")).rpartition(".")[2]
            base = _LAYERS.get(kind, f"layer-{re.sub(r'[^a-z0-9]', '', kind.lower()) or 'other'}")
            used[base] = used.get(base, 0) + 1
            if used[base] > 1:
                stem, _, suffix = base.partition(".")
                base = f"{stem}-{used[base]}" + (f".{suffix}" if suffix else "")
            entries.append((base, layer))
        return [(name, str(e.get("digest", "")), int(e.get("size", 0))) for name, e in entries]

    def inspect(self, location: str, scope: Scope) -> Inspection:
        self.root = Path(location).resolve()
        models = self._models(scope)
        files: dict[str, int] = {}
        warnings = []
        for name, path in models:
            for filename, digest, size in self._layers(path):
                if self._blob(digest):
                    files[digest] = size
                else:
                    warnings.append(Warn("missing-blob", f"{filename} of this model is not on disk", name))
        return Inspection("ollama", str(self.root), refs=tuple(f"tags/{n}" for n, _ in models), revisions=len(models),
                          files=len(files), bytes=sum(files.values()), warnings=tuple(warnings))

    def revisions(self, scope: Scope, after: str | None = None) -> Iterator[Revision]:
        models = self._models(scope)
        names = [n for n, _ in models]
        start = names.index(after) + 1 if after in names else 0
        for name, path in models[start:]:
            yield Revision(name, message=f"Ollama model {name}", refs=(f"tags/{name}",))

    def files(self, revision: str) -> Iterator[FileItem]:
        manifest = dict(self._models(Scope())).get(revision)
        if manifest is None:
            raise NotFound(f"the model {revision} is not there")
        yield FileItem("manifest.json", manifest.stat().st_size, key="manifest:" + manifest.relative_to(self._root()).as_posix())
        for filename, digest, _ in self._layers(manifest):
            blob = self._blob(digest)
            if blob:
                yield FileItem(filename, blob.stat().st_size, {"sha256": digest[-64:]}, key="blob:" + digest[-64:])

    def open(self, item: FileItem, offset: int = 0) -> BinaryIO:
        kind, _, value = item.key.partition(":")
        path = self._blob("sha256:" + value) if kind == "blob" else self._root() / value
        if path is None or self._root().resolve() not in path.resolve().parents:
            raise NotFound(f"{item.path} is not in the store")
        handle = open(path, "rb")
        handle.seek(offset)
        return handle


def _gguf(path: Path) -> dict[str, Any]:
    try:
        with open(path, "rb") as handle:
            return {"tensors": len(gguf_header.tensors(handle.read(_HEADER)))}
    except (ValueError, OSError):
        return {"unreadable_header": True}


class _AppFolder(FolderSource):
    """A folder source that says which app's folder it is and what is in it."""

    PLATFORM: ClassVar[str] = ""

    def _summary(self, files: list[str]) -> dict[str, Any]:
        raise NotImplementedError

    def inspect(self, location: str, scope: Scope) -> Inspection:
        found = super().inspect(location, scope)
        return dataclasses.replace(found, platform=self.PLATFORM)

    def revisions(self, scope: Scope, after: str | None = None) -> Iterator[Revision]:
        files = [path for path, _, _, _ in self._scan(scope)[0]]
        for revision in super().revisions(scope, after):
            yield dataclasses.replace(revision, extra={**revision.extra, **self._summary(files)})


class LmStudioSource(_AppFolder):
    """LM Studio's model folder."""

    PLATFORM = "lmstudio"
    TESTED = "documented"
    SUMMARY = "LM Studio's model folder (publisher/model/file.gguf)"
    CHECKED_AGAINST = ("https://lmstudio.ai/docs/app/advanced/import-model", "2026-12-29")
    MAPPING: ClassVar[tuple[Field, ...]] = (
        Field("GGUF files", "files"), Field("publisher and model name", "imported_from.extra.models"),
        Field("tensor count", "imported_from.extra.models", "source-metadata"), Field("chats and settings", kind="not-mapped"),
    )

    def detect(self, location: str) -> Detection | None:
        root = Path(location)
        if not root.is_dir() or not any(root.glob("*/*/*.gguf")):
            return None
        named = any(part in (".lmstudio", "lm-studio") for part in root.resolve().parts)
        return Detection("lmstudio", str(root.resolve()), confidence="exact" if named else "likely")

    def _summary(self, files: list[str]) -> dict[str, Any]:
        models = {}
        for path in files:
            parts = path.split("/")
            if len(parts) == 3 and parts[2].lower().endswith(".gguf"):
                models[path] = {"publisher": parts[0], "model": parts[1], **_gguf(self._root() / path)}
        return {"models": models}


class DownloadsSource(_AppFolder):
    """Download folders of PyTorch Hub and Keras."""

    PLATFORM = "downloads"
    TESTED = "real"
    SUMMARY = "Download folders of torch hub and Keras"
    CHECKED_AGAINST = ("https://docs.pytorch.org/docs/stable/hub.html", "2026-12-29")
    MAPPING: ClassVar[tuple[Field, ...]] = (
        Field("downloaded files", "files"),
        Field("hash prefix in a torch file name", "imported_from.extra.downloads", "source-metadata"),
        Field("source address", kind="not-mapped", note="these folders do not keep it"),
    )

    def detect(self, location: str) -> Detection | None:
        root = Path(location)
        if not root.is_dir():
            return None
        parts = root.resolve().parts[-3:]
        known = parts[-3:] == ("torch", "hub", "checkpoints") or parts[-2:] == ("torch", "hub") or ".keras" in parts[-2:]
        return Detection("downloads", str(root.resolve())) if known else None

    def _summary(self, files: list[str]) -> dict[str, Any]:
        found = {}
        for path in files:
            prefix = _HASH_PREFIX.search(path)
            if prefix:  # torch names a download after the start of its SHA-256
                found[path] = {"sha256_prefix": prefix[1]}
        return {"downloads": found}


class ComfyUiSource(_AppFolder):
    """ComfyUI model folders and saved workflows."""

    PLATFORM = "comfyui"
    SUMMARY = "ComfyUI: models by kind and saved workflows"
    CHECKED_AGAINST = ("https://github.com/comfyanonymous/ComfyUI/blob/master/folder_paths.py", "2026-12-29")  # not stated there: the workflows folder
    TESTED = "documented"
    MAPPING: ClassVar[tuple[Field, ...]] = (
        Field("models", "files"), Field("model kind", "imported_from.extra.kinds"), Field("workflows", "files"),
        Field("models a workflow uses", "imported_from.extra.workflows", "source-metadata"),
        Field("custom nodes and outputs", kind="not-mapped"),
    )
    KEEP = ("models/", "user/default/workflows/", "workflows/", "extra_model_paths.yaml")

    def detect(self, location: str) -> Detection | None:
        root = Path(location)
        found = (root / "models" / "checkpoints").is_dir() or (root / "extra_model_paths.yaml").is_file()
        return Detection("comfyui", str(root.resolve())) if found else None

    def _scan(self, scope: Scope) -> tuple[list[tuple[str, int, int, str]], list[Warn]]:
        files, skipped = super()._scan(scope)
        return [f for f in files if f[0].startswith(self.KEEP[:3]) or f[0] == self.KEEP[3]], skipped

    def _summary(self, files: list[str]) -> dict[str, Any]:
        kinds: dict[str, int] = {}
        names = {}
        for path in files:
            parts = path.split("/")
            if parts[0] == "models" and len(parts) > 2:
                kinds[parts[1]] = kinds.get(parts[1], 0) + 1
                names[os.path.basename(path)] = path
        workflows = {}
        for path in files:
            if "workflows/" in path and path.endswith(".json"):
                text = _small(self._root() / path).decode("utf-8", "replace").replace("\\\\", "/")
                workflows[path] = sorted(full for name, full in names.items() if f'"{name}"' in text or f'/{name}"' in text)
        return {"kinds": kinds, "workflows": workflows}
