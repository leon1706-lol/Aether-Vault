"""Fetching the index. A client never goes back to an older one and never takes an expired one; installed plugins keep
working offline."""
from __future__ import annotations

import contextlib
import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlsplit

from av_engine import fsutil

from ..rules.plugins import index_verdict
from . import PluginRefused, trust

DEFAULT_URL = "https://leon1706-lol.github.io/Aether-Vault/store/"
MAX_INDEX = 8 * 1024 * 1024
MAX_FILE = 512 * 1024 * 1024


def root() -> Path:
    return fsutil.USER_CONFIG_DIR / "plugins"


def address() -> str:
    """A web address or a folder; `AV_STORE_URL` or a self-hosted store replace AV's own."""
    value = os.environ.get("AV_STORE_URL") or DEFAULT_URL
    return value if value.endswith(("/", os.sep)) else value + "/"


def is_web(url: str) -> bool:
    return urlsplit(url).scheme in ("http", "https")


def read(source: str, limit: int) -> bytes:
    """A web address, a `file:` address or a path, at most `limit` bytes."""
    if is_web(source):
        from ..core.http import Http

        base = urljoin(source, "/")
        content = Http(base, allow_private=bool(os.environ.get("AV_STORE_ALLOW_PRIVATE"))).bytes(source, limit=limit + 1)
    else:
        if source.startswith("file:"):
            from urllib.request import url2pathname

            source = url2pathname(urlsplit(source).path)
        with open(source, "rb") as handle:
            content = handle.read(limit + 1)
    if len(content) > limit:
        raise PluginRefused(f"{source} is larger than {limit} bytes", reason="signature")
    return content


@dataclass(frozen=True)
class Index:
    data: dict[str, Any]
    stale: str = ""  # why the kept copy is shown, when the store could not be asked

    def entries(self) -> list[dict[str, Any]]:
        return list(self.data["plugins"])

    def find(self, plugin_id: str) -> dict[str, Any] | None:
        return next((entry for entry in self.data["plugins"] if entry["id"] == plugin_id), None)


def _keep(path: Path, content: bytes) -> None:
    """Byte for byte, since the signature is over these bytes."""
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_bytes(content)
    os.replace(temporary, path)


def _state() -> dict[str, Any]:
    try:
        return dict(json.loads(fsutil.read_text_with_retry(root() / "state.json")))
    except (OSError, ValueError):
        return {}


def _accept(content: bytes, signature: str, now: int) -> dict[str, Any]:
    index = trust.open_index(content, signature)
    seen = int(_state().get("serial", 0))
    verdict = index_verdict(index["serial"], seen, index["expires"], now)
    if verdict == "older":
        raise PluginRefused(f"the store offers index {index['serial']}, older than {seen} seen before", reason="trust",
                            next_step="Check the store address. An old index can hide that a plugin was blocked.")
    if verdict == "expired":
        raise PluginRefused("the store index has expired", reason="trust",
                            next_step="Try again later, or report it to the store's owner.")
    return index


def fetch(*, offline: bool = False, now: int | None = None) -> Index:
    """The current index; the kept copy (marked `stale`) when the store cannot be reached."""
    now = int(time.time()) if now is None else now
    folder, source = root(), address()
    why = "offline was asked for"
    if not offline:
        try:
            content = read(urljoin(source, "index.json") if is_web(source) else source + "index.json", MAX_INDEX)
            signature = read(urljoin(source, "index.sig") if is_web(source) else source + "index.sig", 1024)
        except PluginRefused:
            raise
        except Exception as error:  # noqa: BLE001 - any transport failure means: use the kept copy
            why = f"the store cannot be reached: {error}"
        else:
            index = _accept(content, signature.decode("ascii", "replace"), now)
            folder.mkdir(parents=True, exist_ok=True)
            _keep(folder / "index.json", content)
            _keep(folder / "index.sig", signature)
            fsutil.atomic_write_json(folder / "state.json", {"serial": index["serial"], "checked": now})
            return Index(index)
    with contextlib.suppress(OSError):
        kept = trust.open_index((folder / "index.json").read_bytes(), (folder / "index.sig").read_text(encoding="ascii"))
        return Index(kept, stale=why)
    raise PluginRefused(f"no store index: {why}, and none was kept", reason="trust",
                        next_step="Run `av plugin search` once while online.")
