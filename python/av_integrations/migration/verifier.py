"""The independent check of a finished migration. It uses no adapter code (a test enforces that): it reads what AV
stored, and the source a second way where there is one: Git itself (Git LFS objects from the disk), DVC's cache through
DVC's own hash lists, or the files on disk. Without a second way the caller passes its own reader and the result says so.
Its hashing is its own on purpose, not `av_core.hashing`: it shares no code with what it checks."""
from __future__ import annotations

import hashlib
import io
import json
import re
import subprocess
import weakref
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any, BinaryIO

from av_engine.integrity import commit_state, object_is_sound
from av_engine.objstore import _pieces, iter_object, object_file

from . import privacy

CHUNK = 1 << 20
#: (revision, path) -> the file at the source, or None when this way cannot tell
Reader = Callable[[str, str], "BinaryIO | None"]

SAME_INTERFACE = "read again through the same interface"


def second_way(platform: str, location: str) -> tuple[Reader | None, str]:
    if platform == "folder" and Path(location).is_dir():
        return _files(Path(location)), "read from disk"
    if platform == "git" and Path(location).is_dir():
        return _git(Path(location)), "read with git cat-file"
    if platform == "dvc" and Path(location).is_dir():
        return _dvc(Path(location)), "read with git cat-file and from the DVC cache"
    return None, SAME_INTERFACE


def _files(root: Path) -> Reader:
    def read(_revision: str, path: str) -> BinaryIO | None:
        found = root / path
        return open(found, "rb") if found.is_file() else None

    return read


_POINTER = re.compile(rb"^oid sha256:([0-9a-f]{64})$", re.M)
_MD5 = re.compile(r"^[ -]*md5:\s*([0-9a-f]{32}(?:\.dir)?)\s*$", re.M)
_OUT = re.compile(r"^[ -]*path:\s*(.+?)\s*$", re.M)


def _outputs(document: str) -> dict[str, str]:
    """Path -> md5 from a `.dvc` file or `dvc.lock`: each list entry that names both."""
    found: dict[str, str] = {}
    for entry in re.split(r"^\s*(?=- )", document, flags=re.M):
        md5, path = _MD5.search(entry), _OUT.search(entry)
        if md5 and path:
            found[path[1].strip("'\"")] = md5[1]
    return found


def _dvc(root: Path) -> Reader:
    """What Git holds, and below it the data DVC names, read from DVC's cache on this disk."""
    tracked = _git(root)

    def cached(md5: str) -> BinaryIO | None:
        store = root / ".dvc" / "cache"
        for held in (store / "files" / "md5" / md5[:2] / md5[2:], store / md5[:2] / md5[2:]):
            if held.is_file():
                return open(held, "rb")
        return None

    def named(revision: str, target: str) -> str:
        parts = target.split("/")
        for folder, document in [("/".join(parts[:-1]), f"{target}.dvc"),
                                 *(("/".join(parts[:n]), "/".join([*parts[:n], "dvc.lock"])) for n in range(len(parts)))]:
            found = tracked(revision, document)
            if found is not None:
                outputs = _outputs(found.read().decode("utf-8", "replace"))
                md5 = outputs.get(target[len(folder) + 1 if folder else 0:])
                if md5:
                    return md5
        return ""

    def read(revision: str, path: str) -> BinaryIO | None:
        found = tracked(revision, path)
        if found is not None:
            return found
        parts = path.split("/")
        for length in range(len(parts), 0, -1):
            md5 = named(revision, "/".join(parts[:length]))
            if not md5:
                continue
            if not md5.endswith(".dir"):
                return cached(md5) if length == len(parts) else None
            listing = cached(md5)
            if listing is None:
                return None
            inside = "/".join(parts[length:])
            with listing:
                try:
                    md5 = next((str(e["md5"]) for e in json.load(listing) if e["relpath"] == inside), "")
                except (ValueError, KeyError, TypeError):
                    return None
            # the source wrote this name; it becomes part of a path, so it has to be a hash and nothing else
            return cached(md5) if re.fullmatch(r"[0-9a-f]{32}", md5) else None
        return None

    return read


def _git(root: Path) -> Reader:
    """Its own `git cat-file --batch`, which ends with this process. A Git LFS pointer is followed to the object on
    this disk."""
    common = subprocess.run(["git", "-C", str(root), "rev-parse", "--git-common-dir"], capture_output=True, text=True,
                            check=False).stdout.strip()
    process = subprocess.Popen(["git", "-C", str(root), "--no-replace-objects", "cat-file", "--batch"],
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

    def read(revision: str, path: str) -> BinaryIO | None:
        assert process.stdin is not None and process.stdout is not None
        if "\n" in path:  # one request is one line
            return None
        process.stdin.write(f"{revision}:{path}\n".encode("utf-8", "surrogateescape"))
        process.stdin.flush()
        header = process.stdout.readline().split()
        if len(header) != 3 or header[1] != b"blob":
            return None
        data = process.stdout.read(int(header[2]) + 1)[:-1]
        if not data.startswith(b"version https://git-lfs"):
            return io.BytesIO(data)
        pointer = _POINTER.search(data)
        if not pointer or not common:
            return None
        oid = pointer[1].decode()
        held = root / common / "lfs" / "objects" / oid[:2] / oid[2:4] / oid
        return open(held, "rb") if held.is_file() else None

    weakref.finalize(read, process.kill)
    return read


def _digest(handle: BinaryIO, redacted: bool) -> str:
    if redacted:
        clean = io.BytesIO()
        privacy.redact(handle, clean)
        return hashlib.sha256(clean.getvalue()).hexdigest()
    digest = hashlib.sha256()
    for block in iter(lambda: handle.read(CHUNK), b""):
        digest.update(block)
    return digest.hexdigest()


def check(repo_root: Path, mapping: Mapping[str, str], items: Iterable[Mapping[str, Any]], platform: str,
          location: str, fallback: Reader | None = None) -> dict[str, Any]:
    """`{checked, total, problems, how}` over the items that were copied."""
    reader, how = second_way(platform, location)
    held: str | None = None
    tree: dict[str, Any] | None = None
    problems: list[dict[str, str]] = []
    total = checked = 0
    for item in items:
        if not item["transferred"]:
            continue
        total += 1
        commit_hash = mapping.get(item["revision"], "")
        if commit_hash != held:  # items come revision by revision; every tree at once would fill the memory
            found = commit_state(repo_root / ".av" / "commits" / f"{commit_hash}.json")[1]
            held, tree = commit_hash, found.get("tree") if found else None
        entry = (tree or {}).get(item["path"])
        why = ""
        if entry is None:
            why = "the commit does not hold it"
        elif entry["hash"] != item["sha256"]:
            why = "the commit holds other content"
        else:
            stored = object_file(repo_root, entry["hash"])
            if stored.is_file() and not object_is_sound(repo_root, entry["hash"], stored):
                why = "the stored object is damaged"
        if not why:
            handle = reader(item["revision"], item["path"]) if reader else None
            if handle is None and fallback:
                handle, how = fallback(item["revision"], item["path"]), SAME_INTERFACE
            if handle is None:
                why = "it cannot be read at the source any more"
            else:
                with handle:
                    if _digest(handle, item["state"] == "converted") != item["sha256"]:
                        why = "the source holds other content"
        if why:
            problems.append({"item": item["path"], "revision": item["revision"], "reason": why})
        else:
            checked += 1
    return {"checked": checked, "total": total, "problems": problems, "how": how}


def _stored(repo_root: Path, entry: Mapping[str, Any]) -> bytes:
    return b"".join(block for piece in _pieces(dict(entry)) for block in iter_object(object_file(repo_root, piece)))


def _measures(points: Iterable[tuple[str, Any]]) -> str:
    """Per metric: how many points, and the first, last, smallest and largest value."""
    found: dict[str, list[Any]] = {}
    for name, value in points:
        if name not in found:
            found[name] = [0, value, value, value, value]
        kept = found[name]
        kept[0], kept[2] = kept[0] + 1, value
        kept[3], kept[4] = min(kept[3], value), max(kept[4], value)
    return json.dumps(found, sort_keys=True)


def meaning(repo_root: Path, mapping: Mapping[str, str],
            runs: Iterable[tuple[str, str, Mapping[str, Any]]]) -> dict[str, Any]:
    """`(revision, folder, run as the source says it)` against the stored run: parameters, status, times, parent and
    commit, and each metric's number of points and first, last, smallest and largest value. A parent run that was not
    brought is a broken link."""
    problems: list[dict[str, str]] = []
    links: list[dict[str, str]] = []
    total = 0
    listed = list(runs)
    ids = {said["id"] for _, _, said in listed}
    for revision, folder, said in listed:
        total += 1
        found = commit_state(repo_root / ".av" / "commits" / f"{mapping.get(revision, '')}.json")[1]
        tree = (found or {}).get("tree") or {}
        record, metrics = tree.get(f"runs/{folder}/run.json"), tree.get(f"runs/{folder}/metrics.jsonl")
        if record is None or metrics is None:
            problems.append({"item": said["id"], "revision": revision, "reason": "the run is not stored"})
            continue
        kept = json.loads(_stored(repo_root, record))
        parent = said.get("parent") or ""
        if parent:
            links.append({"kind": "child-of", "from": said["id"], "to": parent})
            if parent not in ids:
                problems.append({"item": said["id"], "revision": revision, "reason": "its parent run was not brought"})
        different = [name for name in ("params", "status", "started", "ended", "parent", "commit")
                     if json.dumps(kept.get(name), sort_keys=True) != json.dumps(said.get(name), sort_keys=True,
                                                                               default=str)]
        rows = [json.loads(line) for line in _stored(repo_root, metrics).splitlines()]
        if _measures((r["name"], r["value"]) for r in rows) != _measures(
                (series["name"], point["value"]) for series in said.get("metrics", ()) for point in series["points"]):
            different.append("metrics")
        if different:
            problems.append({"item": said["id"], "revision": revision, "reason": "differs in " + ", ".join(different)})
    return {"total": total, "problems": problems, "links": links}


def commits(repo_root: Path, mapping: Mapping[str, str]) -> Iterable[tuple[str, str, dict[str, Any]]]:
    """(source id, commit hash, commit) of what was imported."""
    for source_id, commit_hash in sorted(mapping.items()):
        path = repo_root / ".av" / "commits" / f"{commit_hash}.json"
        yield source_id, commit_hash, json.loads(path.read_text(encoding="utf-8"))
