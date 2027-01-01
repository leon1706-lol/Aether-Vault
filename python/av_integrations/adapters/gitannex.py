"""git-annex and DataLad inside a Git repository: files that are only a key, their content below `.git/annex/objects`,
and the addresses the `git-annex` branch knows for them."""
from __future__ import annotations

import os
import re
from collections.abc import Callable
from pathlib import Path

from av_engine.fsutil import long_path

# keys are written with these replacements wherever they are a file name
_ESCAPES = str.maketrans({"&": "&a", "%": "&s", ":": "&c", "/": "%"})
_KEY = re.compile(r"(?P<backend>[A-Z0-9_]+)(?:-s(?P<size>\d+))?(?:-[mSC]\d+)*--(?P<name>.+)")
_POINTER = b"/annex/objects/"
_HASHES = {"SHA256": ("sha256", 64), "SHA256E": ("sha256", 64), "SHA1": ("sha1", 40), "SHA1E": ("sha1", 40),
           "MD5": ("md5", 32), "MD5E": ("md5", 32), "SHA512": ("sha512", 128), "SHA512E": ("sha512", 128)}


def key_of(content: bytes, link: bool) -> str:
    """The key, in its file name form, of a blob that stands for annexed content; "" for any other blob."""
    text = content.decode("utf-8", "surrogateescape").strip()
    if link:
        found = text.rsplit("/", 1)[-1] if ".git/annex/objects/" in text else ""
    else:
        found = text[len(_POINTER):].translate(_ESCAPES) if content.startswith(_POINTER) else ""
    return found if _KEY.fullmatch(found) else ""


def facts(key: str) -> tuple[dict[str, str], int]:
    """`(hashes, size)` the key itself states."""
    match = _KEY.fullmatch(key)
    assert match
    kind, length = _HASHES.get(match["backend"], ("", 0))
    digest = match["name"][:length]
    hashes = {kind: digest} if kind and re.fullmatch(f"[0-9a-f]{{{length}}}", digest) else {}
    return hashes, int(match["size"] or 0)


class Annex:
    def __init__(self, git_dir: Path, git: Callable[..., bytes]) -> None:
        self.git_dir, self.git = git_dir, git
        self._objects: dict[str, Path] | None = None
        self._logs: dict[str, str] | None = None

    def find(self, key: str) -> Path | None:
        if self._objects is None:
            self._objects = {}
            # the key appears twice in the path, which passes the 260 characters Windows allows without the prefix
            for folder, _, names in os.walk(long_path(self.git_dir / "annex" / "objects")):
                for name in names:
                    path = Path(folder) / name
                    if not path.is_symlink():
                        self._objects[name] = path
        return self._objects.get(key)

    def address(self, key: str) -> str:
        """An address the `git-annex` branch records for the content, else ""."""
        if self._logs is None:
            self._logs = {}
            listed = self.git("for-each-ref", "--format=%(refname)", "refs/heads/git-annex")
            if listed.strip():
                for record in self.git("ls-tree", "-r", "-z", "refs/heads/git-annex").split(b"\0"):
                    meta, _, raw = record.partition(b"\t")
                    name = raw.decode("utf-8", "surrogateescape").rsplit("/", 1)[-1]
                    if name.endswith(".log.web"):
                        self._logs[name[:-len(".log.web")]] = meta.split()[2].decode()
        blob = self._logs.get(key)
        if not blob:
            return ""
        for line in self.git("cat-file", "blob", blob).decode("utf-8", "replace").splitlines():
            parts = line.split(" ", 2)
            if len(parts) == 3 and parts[1] == "1":
                return parts[2]
        return ""
