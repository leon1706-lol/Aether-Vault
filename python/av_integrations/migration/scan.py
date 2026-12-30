"""Everything on this computer that could move: the usual places of the supported tools and the folders named.
Reads names, sizes and each source's own small description files; changes nothing."""
from __future__ import annotations

import os
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any

from av_plugin_sdk.context import Context
from av_plugin_sdk.errors import PluginError

from .. import adapters

#: entries looked at per folder; a bigger one is reported as "at least"
ENTRIES = 200_000
_SKIPPED = {"node_modules", "__pycache__", "venv", ".venv", "AppData", "Library"}


def usual_places() -> list[tuple[str, Path]]:
    """`(adapter, folder)` of every tool that keeps its data in a known place."""
    home = Path.home()

    def setting(name: str, default: Path) -> Path:
        return Path(os.environ[name]) if os.environ.get(name) else default

    cache = setting("XDG_CACHE_HOME", home / ".cache")
    return [
        ("ollama", setting("OLLAMA_MODELS", home / ".ollama" / "models")),
        ("lmstudio", home / ".lmstudio" / "models"), ("lmstudio", cache / "lm-studio" / "models"),
        ("comfyui", home / "ComfyUI"), ("comfyui", home / "Documents" / "ComfyUI"),
        ("huggingface", setting("HF_HUB_CACHE", setting("HF_HOME", cache / "huggingface") / "hub")),
        ("downloads", setting("TORCH_HOME", cache / "torch") / "hub" / "checkpoints"),
        ("downloads", setting("KERAS_HOME", home / ".keras") / "models"),
    ]


def size_of(folder: Path) -> tuple[int, bool]:
    """Bytes below `folder`, and whether the count stopped early."""
    total, seen, pending = 0, 0, [folder]
    while pending:
        try:
            entries = list(os.scandir(pending.pop()))
        except OSError:
            continue
        for entry in entries:
            seen += 1
            if seen > ENTRIES:
                return total, True
            if entry.is_dir(follow_symlinks=False):
                pending.append(Path(entry.path))
            elif entry.is_file(follow_symlinks=False):
                total += entry.stat(follow_symlinks=False).st_size
    return total, False


def _inside(folder: Path) -> Iterator[Path]:
    yield folder
    try:
        children = sorted(p for p in folder.iterdir() if p.is_dir())
    except OSError:
        return
    yield from (p for p in children if not p.name.startswith(".") and p.name not in _SKIPPED)


def _recognise(folder: Path, names: Iterable[str]) -> str:
    for name in names:
        try:
            if adapters.create(name, Context(adapter=name)).detect(str(folder)):
                return name
        except (PluginError, OSError):
            continue
    return ""


def scan(folders: Iterable[Path] = (), *, usual: bool = True) -> list[dict[str, Any]]:
    """One row per place found: the tool, the size, whether AV already holds it, and the command that moves it."""
    found: dict[Path, str] = {}
    for name, folder in usual_places() if usual else []:
        if folder.is_dir() and any(folder.iterdir()):
            found.setdefault(folder.resolve(), name)
    every = [n for n in adapters.SOURCES if n not in ("folder", "package")]
    for base in folders:
        for folder in _inside(Path(base)):
            name = _recognise(folder, every)
            if name:
                found.setdefault(folder.resolve(), name)
    rows = []
    for folder, name in sorted(found.items()):
        size, more = size_of(folder)
        quoted = f'"{folder}"' if " " in str(folder) else str(folder)
        rows.append({"path": str(folder), "source": name, "bytes": size, "at_least": more,
                     "in_av": (folder / ".av").is_dir(), "command": f"av migrate from {name} {quoted}"})
    return rows
