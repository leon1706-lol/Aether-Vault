"""What a project is made of and what it needs from elsewhere, and the order several projects are moved in. Read from
small settings files; nothing is run and nothing is changed."""
from __future__ import annotations

import configparser
import re
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

from av_areas.runs.service.cards import DATA_EXTS, MODEL_EXTS
from av_plugin_sdk.errors import PluginError

from ..core.yamlfile import load_yaml
from ..rules.order import order

_MOST_BYTES, _MOST_FILES = 1 << 20, 2000
_SECRET = re.compile(r"(?<=://)[^/@\s]+@")


def _text(path: Path) -> str:
    if not path.is_file() or path.stat().st_size > _MOST_BYTES:
        return ""
    return path.read_text(encoding="utf-8", errors="replace")


def _yaml(path: Path) -> dict[str, Any]:
    text = _text(path)
    try:
        return load_yaml(text.encode(), path.name) if text else {}
    except PluginError:
        return {}


def _urls(path: Path) -> list[str]:
    """The `url =` values of an ini-like file (`.gitmodules`, `.lfsconfig`, `.dvc/config`, `.git/config`)."""
    parser = configparser.ConfigParser(strict=False, interpolation=None)
    try:
        parser.read_string("\n".join(line.strip() for line in _text(path).splitlines()))
    except configparser.Error:
        return []
    return [_SECRET.sub("", parser[name]["url"]) for name in parser.sections() if "url" in parser[name]]


def _named(found: Any, key: str) -> list[dict[str, Any]]:
    return [entry for entry in found.get(key) or [] if isinstance(entry, dict)] if isinstance(found, dict) else []


def _dvc_files(project: Path) -> Iterable[Path]:
    for number, path in enumerate(sorted(project.rglob("*.dvc"))):
        if number >= _MOST_FILES:
            return
        if path.is_file() and ".git" not in path.parts:
            yield path


def needs_of(project: Path) -> list[dict[str, str]]:
    """What the project takes from somewhere else: `kind` and `address`, without sign-in data."""
    found = [{"kind": "submodule", "address": url} for url in _urls(project / ".gitmodules")]
    for path in _dvc_files(project):
        for entry in _named(_yaml(path), "deps"):
            repo = entry.get("repo")
            if isinstance(repo, dict) and isinstance(repo.get("url"), str):
                found.append({"kind": "data from another project", "address": _SECRET.sub("", repo["url"])})
    found += [{"kind": "dvc remote", "address": url} for url in _urls(project / ".dvc" / "config")]
    found += [{"kind": "lfs server", "address": url} for url in _urls(project / ".lfsconfig")]
    return found


def parts(project: Path, files: Iterable[str]) -> list[dict[str, str]]:
    """The datasets, models and pipelines a project holds."""
    found = []
    for path in _dvc_files(project):
        found += [{"kind": "dataset", "name": (path.parent / str(out["path"])).relative_to(project).as_posix()}
                  for out in _named(_yaml(path), "outs") if "path" in out]
    for name in sorted(set(files)):
        suffix = Path(name).suffix.lower()
        if suffix in MODEL_EXTS:
            found.append({"kind": "model", "name": name})
        elif suffix in DATA_EXTS:
            found.append({"kind": "dataset", "name": name})
    stages = _yaml(project / "dvc.yaml").get("stages")
    found += [{"kind": "pipeline", "name": str(name)} for name in (stages if isinstance(stages, dict) else {})]
    found += [{"kind": "pipeline", "name": path.relative_to(project).as_posix()}
              for path in sorted(project.glob(".github/workflows/*.y*ml"))]
    if _text(project / ".gitlab-ci.yml"):
        found.append({"kind": "pipeline", "name": ".gitlab-ci.yml"})
    return found


def graph(project: Path, source: str, files: Iterable[str], runs: Iterable[str]) -> dict[str, Any]:
    """The project with what it holds and needs, as nodes and edges and as a Mermaid graph. An edge points from what
    is needed or held towards the project."""
    nodes = [{"id": "n0", "kind": "repository", "name": source}]
    held = parts(project, files) + [{"kind": "run", "name": name} for name in sorted(set(runs))]
    outside = [{"kind": entry["kind"], "name": entry["address"]} for entry in needs_of(project)]
    edges = []
    for entry in held + outside:
        nodes.append({"id": f"n{len(nodes)}", **entry})
        edges.append([nodes[-1]["id"], "n0"])
    lines = ["graph LR"] + [f"  {n['id']}[\"{n['kind']}: {n['name'].replace(chr(34), chr(39))}\"]" for n in nodes]
    lines += [f"  {a} --> {b}" for a, b in edges]
    return {"nodes": nodes, "edges": edges, "mermaid": "\n".join(lines) + "\n"}


def _same(address: str) -> str:
    return address.replace("\\", "/").rstrip("/").removesuffix(".git").lower()


def arrange(projects: Sequence[Path]) -> tuple[list[Path], list[Path]]:
    """The folders in the order to move them, and those in or behind a circle of needs. A project needs another when
    it names its folder or the address that folder was cloned from."""
    known: dict[str, Path] = {}
    for project in projects:
        for name in [project.resolve().as_posix(), *_urls(project / ".git" / "config")]:
            known.setdefault(_same(name), project)
    needs: dict[str, list[str]] = {}
    for project in projects:
        for entry in needs_of(project):
            address = entry["address"]
            local = "://" not in address and not re.match(r"^[\w.-]+@[\w.-]+:", address)
            other = known.get(_same((project / address).resolve().as_posix() if local else address))
            if other is not None and other != project:
                needs.setdefault(str(project), []).append(str(other))
    ordered, stuck = order([str(p) for p in projects], needs)
    return [Path(p) for p in ordered], [Path(p) for p in stuck]
