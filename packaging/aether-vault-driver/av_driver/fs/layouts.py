"""A pinned version shown the way an AI app expects it (`--layout`), without a second copy: the files are the same pieces under
other names, plus the few small files the app reads to find them. Names are decided by `rules/layouts`."""
from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path

from av_driver.errors import DriverError
from av_driver.rules import layouts
from av_sdk import storage

OLLAMA = "ollama"
NAMES = (layouts.HUGGINGFACE, layouts.COMFYUI, OLLAMA)
# what the layouts were last checked against (`scripts/driver_apps_check.py`, weekly in CI)
TESTED = {layouts.HUGGINGFACE: "huggingface_hub 2.7.0", layouts.COMFYUI: "ComfyUI folder_paths.py of 2026-12-25", OLLAMA: "Ollama 0.40.25"}
OLLAMA_MODEL = "application/vnd.ollama.image.model"
OLLAMA_CONFIG = "application/vnd.docker.container.image.v1+json"
OLLAMA_MANIFEST = "application/vnd.docker.distribution.manifest.v2+json"


@dataclass(frozen=True)
class Arranged:
    snapshot: storage.Snapshot
    made: dict[str, bytes]  # digest -> content of the small files that are not in the version


def clean_name(text: str, *, lower: bool = False) -> str:
    out = re.sub(r"[^A-Za-z0-9._-]+", "-", text).strip("-.") or "model"
    return out.lower() if lower else out


def synthetic(path: str, content: bytes, made: dict[str, bytes]) -> storage.FileEntry:
    digest = hashlib.sha256(content).hexdigest()
    made[digest] = content
    return storage.FileEntry(path, len(content), digest, "layout", "whole", (storage.Piece(digest, 0, len(content)),))


def arrange(snapshot: storage.Snapshot, layout: str, name: str, mount_path: str) -> Arranged:
    """`name` is the model's name in the app (for Hugging Face "org--model"); `mount_path` where the folder will be."""
    if layout not in NAMES:
        raise DriverError("validation", f"there is no layout '{layout}'")
    made: dict[str, bytes] = {}
    if layout == OLLAMA:
        files = _ollama(snapshot.files, clean_name(name, lower=True), made)
    else:
        repo = name if layout != layouts.HUGGINGFACE or "--" in name else f"local--{name}"
        shown, problem = layouts.arrange(layout, list(snapshot.files), "--".join(clean_name(p) for p in repo.split("--")), snapshot.commit)
        if problem:
            raise DriverError("mount_failed", f"this version cannot be shown as {layout}: {problem}")
        files = {target: replace(snapshot.files[source], path=target) for target, source in shown}
        if layout == layouts.HUGGINGFACE and files:
            ref = next(iter(files)).split("/snapshots/")[0] + "/refs/main"
            files[ref] = synthetic(ref, snapshot.commit.encode(), made)
        if layout == layouts.COMFYUI and files:
            folders = sorted({path.split("/")[1] for path in files})
            base = Path(os.path.abspath(mount_path), "models").as_posix()
            text = "av_driver:\n" + f"  base_path: {json.dumps(base)}\n" + "".join(f"  {f}: {f}/\n" for f in folders)
            files["extra_model_paths.yaml"] = synthetic("extra_model_paths.yaml", text.encode(), made)
    if not files:
        raise DriverError("mount_failed", f"this version has no file the {layout} layout shows")
    return Arranged(replace(snapshot, files=files), made)


def _ollama(files: Mapping[str, storage.FileEntry], name: str, made: dict[str, bytes]) -> dict[str, storage.FileEntry]:
    """One Ollama model per GGUF file: `name` for a single one, `name` with the file's name as tag otherwise. Blobs are
    named by the file's SHA-256, which the vault already knows."""
    models = sorted(path for path in files if path.lower().endswith(".gguf"))
    out: dict[str, storage.FileEntry] = {}
    tags: set[str] = set()
    for path in models:
        entry = files[path]
        tag = "latest" if len(models) == 1 else clean_name(Path(path).stem, lower=True)
        while tag in tags:
            tag += "-2"
        tags.add(tag)
        config = json.dumps({"model_format": "gguf", "model_family": "", "rootfs": {"type": "layers", "diff_ids": [f"sha256:{entry.hash}"]}},
                            separators=(",", ":"), sort_keys=True).encode()
        config_digest = hashlib.sha256(config).hexdigest()
        manifest = json.dumps({"schemaVersion": 2, "mediaType": OLLAMA_MANIFEST,
                               "config": {"mediaType": OLLAMA_CONFIG, "digest": f"sha256:{config_digest}", "size": len(config)},
                               "layers": [{"mediaType": OLLAMA_MODEL, "digest": f"sha256:{entry.hash}", "size": entry.size}]},
                              separators=(",", ":")).encode()
        blob, config_path = f"blobs/sha256-{entry.hash}", f"blobs/sha256-{config_digest}"
        target = f"manifests/registry.ollama.ai/library/{name}/{tag}"
        out[blob] = replace(entry, path=blob)
        out[config_path] = synthetic(config_path, config, made)
        out[target] = synthetic(target, manifest, made)
    return out
