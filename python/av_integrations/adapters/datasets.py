"""What a folder's files are: COCO, YOLO, WebDataset and FiftyOne data sets and Jupyter notebooks. The files themselves are never
changed or run; only a description goes into the record."""
from __future__ import annotations

import re
import tarfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from av_engine.sci import notebook
from av_engine.sci.formats import SciError
from av_plugin_sdk.errors import Damaged
from av_plugin_sdk.types import Warn

from ..core.limits import load_json
from ..core.yamlfile import load_yaml

_SMALL = 256 * 1024 * 1024
_COCO = re.compile(r"(?:^|/)(?:annotations/[^/]+|[^/]*coco[^/]*|instances_[^/]+)\.json$", re.IGNORECASE)
_IMPORT = re.compile(r"^\s*(?:import|from)\s+([A-Za-z_][A-Za-z0-9_]*)", re.MULTILINE)
_IMAGES = (".jpg", ".jpeg", ".png", ".bmp", ".webp", ".tif", ".tiff")


def _read(path: Path) -> bytes | None:
    if path.stat().st_size > _SMALL:
        return None
    return path.read_bytes()


def _coco(root: Path, path: str, names: set[str], warnings: list[Warn]) -> dict[str, Any] | None:
    data = _read(root / path)
    body = load_json(data) if data is not None else None
    if not isinstance(body, dict) or not {"images", "annotations", "categories"} <= set(body):
        return None
    missing = sum(1 for image in body["images"] if str(image.get("file_name", "")).rsplit("/", 1)[-1] not in names)
    if missing:
        warnings.append(Warn("missing-images", f"{missing} images the annotations name are not in the folder", path))
    return {"format": "coco", "classes": [str(c.get("name")) for c in body["categories"]],
            "images": len(body["images"]), "annotations": len(body["annotations"]), "missing_images": missing}


def _yolo(root: Path, path: str, files: Sequence[str], warnings: list[Warn]) -> dict[str, Any] | None:
    data = _read(root / path)
    if data is None:
        return None
    body = load_yaml(data, path)
    splits = {key: str(body[key]) for key in ("train", "val", "test") if body.get(key)}
    if "names" not in body or not splits:
        return None
    names = body["names"]
    classes = [str(names[k]) for k in sorted(names)] if isinstance(names, dict) else [str(n) for n in names]
    stems = {f.rsplit(".", 1)[0] for f in files if f.endswith(".txt")}
    images = [f for f in files if f.lower().endswith(_IMAGES)]
    unlabelled = 0
    for image in images:
        stem = image.rsplit(".", 1)[0]
        label = f"labels/{stem[len('images/'):]}" if stem.startswith("images/") else stem.replace("/images/", "/labels/")
        unlabelled += label not in stems
    if unlabelled:
        warnings.append(Warn("unlabelled", f"{unlabelled} images have no label file", path))
    return {"format": "yolo", "classes": classes, "splits": splits, "images": len(images), "unlabelled": unlabelled}


def _fiftyone(root: Path, path: str, files: Sequence[str], warnings: list[Warn]) -> dict[str, Any] | None:
    """A `FiftyOneDataset` export folder: `samples.json` beside `metadata.json`."""
    folder = path.rpartition("/")[0]
    prefix = f"{folder}/" if folder else ""
    present = set(files)
    if f"{prefix}metadata.json" not in present:
        return None
    data, meta_data = _read(root / path), _read(root / f"{prefix}metadata.json")
    if data is None or meta_data is None:
        return None
    samples, meta = load_json(data).get("samples"), load_json(meta_data)
    if not isinstance(samples, list):
        return None
    tags: dict[str, int] = {}
    fields: dict[str, str] = {}
    missing = 0
    for sample in samples:
        missing += f"{prefix}{sample.get('filepath', '')}" not in present
        for tag in sample.get("tags") or []:
            tags[str(tag)] = tags.get(str(tag), 0) + 1
        for name, value in sample.items():
            if isinstance(value, dict) and "_cls" in value:
                fields[name] = str(value["_cls"])
    if missing:
        warnings.append(Warn("missing-images", f"{missing} files the samples name are not in the folder", path))
    return {"format": "fiftyone", "name": str(meta.get("name", "")), "samples": len(samples), "tags": tags,
            "label_fields": fields, "classes": meta.get("classes") or {}, "info": meta.get("info") or {},
            "missing_images": missing}


def _shards(root: Path, files: Sequence[str]) -> dict[str, Any] | None:
    shards = [f for f in files if f.endswith((".tar", ".tar.gz", ".tgz"))]
    samples: dict[str, int] = {}
    kinds: set[str] = set()
    for shard in shards:
        try:
            with tarfile.open(root / shard) as archive:
                names = [m.name for m in archive if m.isfile()]
        except (tarfile.TarError, OSError, EOFError):
            continue
        keys = set()
        for name in names:
            folder, _, base = name.rpartition("/")
            stem, dot, kind = base.partition(".")
            if stem and dot:
                keys.add(f"{folder}/{stem}")
                kinds.add(kind.lower())
        # a shard repeats its keys: several files to each sample
        if keys and len(names) >= 2 * len(keys):
            split = re.sub(r"[-_.]?\d+.*$", "", shard.rsplit("/", 1)[-1]) or "data"
            samples[split] = samples.get(split, 0) + len(keys)
    if not samples:
        return None
    return {"format": "webdataset", "shards": len(shards), "samples": samples, "members": sorted(kinds)}


def _notebook(root: Path, path: str) -> dict[str, Any] | None:
    data = _read(root / path)
    if data is None:
        return None
    try:
        cells = notebook.read_cells(str(root / path))
        body = load_json(data)
    except (SciError, Damaged, AttributeError, TypeError):
        return None
    meta = body.get("metadata") or {}
    outputs = sorted({mime for cell in body.get("cells") or [] for output in cell.get("outputs") or []
                      for mime in (output.get("data") or {output.get("output_type", ""): 0})})
    code = "\n".join(c["source"] for c in cells if c["type"] == "code")
    return {"kernel": str((meta.get("kernelspec") or {}).get("name", "")),
            "language": str((meta.get("language_info") or {}).get("name", "")),
            "version": str((meta.get("language_info") or {}).get("version", "")),
            "cells": len(cells), "packages": sorted(set(_IMPORT.findall(code))), "outputs": outputs}


def describe(root: Path, files: Sequence[str]) -> tuple[dict[str, Any], list[Warn]]:
    """`(record entries, warnings)` for the files of one folder."""
    warnings: list[Warn] = []
    names = {f.rsplit("/", 1)[-1] for f in files}
    sets: dict[str, Any] = {}
    notebooks: dict[str, Any] = {}
    for path in files:
        found = None
        try:
            if _COCO.search(path):
                found = _coco(root, path, names, warnings)
            elif path.rsplit("/", 1)[-1] == "samples.json":
                found = _fiftyone(root, path, files, warnings)
            elif path.rsplit("/", 1)[-1] in ("data.yaml", "dataset.yaml"):
                found = _yolo(root, path, files, warnings)
            elif path.endswith(".ipynb"):
                entry = _notebook(root, path)
                if entry:
                    notebooks[path] = entry
        except (Damaged, AttributeError, TypeError, ValueError):
            warnings.append(Warn("unreadable", "the file looks like a data set description but cannot be read", path))
        if found:
            sets[path] = found
    shards = _shards(root, files)
    if shards:
        sets["webdataset"] = shards
    record: dict[str, Any] = {}
    if sets:
        record["datasets"] = sets
    if notebooks:
        record["notebooks"] = notebooks
    return record, warnings
