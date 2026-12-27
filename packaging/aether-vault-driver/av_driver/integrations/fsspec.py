"""`av://` for every library that reads through fsspec (pandas, Dask, PyArrow, Hugging Face `datasets`...), without a mount.

    import pandas
    pandas.read_csv("av://project@v1.2.0/data/train.csv")

A branch or tag is resolved once per filesystem object, so one job sees one version; `invalidate_cache()` looks again."""
from __future__ import annotations

import datetime
import functools
from collections.abc import Callable
from typing import Any, TypeVar

import fsspec
from fsspec.spec import AbstractBufferedFile, AbstractFileSystem

from av_driver import addresses, api
from av_driver.rules import urls
from av_sdk import storage

F = TypeVar("F", bound=Callable[..., Any])


def _missing_is_file_not_found(call: F) -> F:
    @functools.wraps(call)
    def run(*args: Any, **kwargs: Any) -> Any:
        try:
            return call(*args, **kwargs)
        except storage.StorageError as error:
            if error.reason in ("not_found", "unknown_revision"):
                raise FileNotFoundError(str(error)) from error
            raise

    return run  # type: ignore[return-value]


class AvFileSystem(AbstractFileSystem):  # type: ignore[misc]
    """Read-only. `repo` is a repository folder or `remote://NAME`; by default the one you are in, else `origin`."""

    protocol = "av"

    def __init__(self, repo: str | None = None, require_pinned: bool = False, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.repo, self.require_pinned = repo, require_pinned
        self._opened: dict[str, addresses.Opened] = {}

    @classmethod
    def _strip_protocol(cls, path: Any) -> Any:
        if isinstance(path, list):
            return [cls._strip_protocol(p) for p in path]
        return str(path).removeprefix("av://").rstrip("/")

    def _locate(self, path: str) -> tuple[addresses.Opened, urls.Address]:
        address = addresses.parse("av://" + self._strip_protocol(path))
        root = address if address.digest else urls.Address(remote=address.remote, project=address.project, ref=address.ref)
        key = urls.render(urls.Address(digest=address.digest)) if address.digest else urls.render(root)
        if key not in self._opened:
            self._opened[key] = api.open_address(key, self.repo, None, self.require_pinned)
        return self._opened[key], address

    def _file(self, path: str) -> tuple[addresses.Opened, urls.Address, storage.FileEntry | None]:
        opened, address = self._locate(path)
        if address.digest:
            return opened, address, opened.entry
        assert opened.version.snapshot is not None
        return opened, address, addresses.select(opened.version.snapshot, address)

    @_missing_is_file_not_found
    def info(self, path: str, **kwargs: Any) -> dict[str, Any]:
        path = self._strip_protocol(path)
        opened, address, entry = self._file(path)
        if entry is None:
            return {"name": path, "size": 0, "type": "directory"}
        size = opened.version.tensors("/".join(address.path)).info(address.tensor).size if address.tensor else entry.size
        return {"name": path, "size": size, "type": "file", "hash": entry.hash}

    @_missing_is_file_not_found
    def ls(self, path: str, detail: bool = True, **kwargs: Any) -> list[Any]:
        path = self._strip_protocol(path)
        opened, address, entry = self._file(path)
        if entry is not None:
            rows = [self.info(path)]
        else:
            assert opened.version.snapshot is not None
            prefix = "".join(part + "/" for part in address.path)
            found: dict[str, dict[str, Any]] = {}
            for name, file in sorted(opened.version.snapshot.files.items()):
                if not name.startswith(prefix):
                    continue
                child, deeper, _ = name[len(prefix):].partition("/")
                shown = f"{path}/{urls.encode(child)}"
                found[child] = ({"name": shown, "size": 0, "type": "directory"} if deeper
                                else {"name": shown, "size": file.size, "type": "file", "hash": file.hash})
            rows = list(found.values())
        return rows if detail else [row["name"] for row in rows]

    @_missing_is_file_not_found
    def cat_file(self, path: str, start: int | None = None, end: int | None = None, **kwargs: Any) -> bytes:
        opened, address, entry = self._file(path)
        if entry is None:
            raise IsADirectoryError(path)
        tensor = opened.version.tensors("/".join(address.path)).get_tensor(address.tensor) if address.tensor else None
        size = entry.size if tensor is None else len(tensor)
        first, last = slice(start, end).indices(size)[:2]
        if tensor is not None:
            return tensor[first:last]
        return opened.version.read(entry, first, max(0, last - first))

    @_missing_is_file_not_found
    def modified(self, path: str) -> datetime.datetime:
        opened, _address, _entry = self._file(path)
        assert opened.version.snapshot is not None
        return datetime.datetime.fromtimestamp(opened.version.snapshot.timestamp, tz=datetime.timezone.utc)

    def ukey(self, path: str) -> str:
        return str(self.info(path).get("hash") or self.info(path)["name"])

    def _open(self, path: str, mode: str = "rb", **kwargs: Any) -> AvFile:
        if mode != "rb":
            raise PermissionError("av:// addresses are read-only: to change files, mount an overlay (av fs mount --mode overlay)")
        return AvFile(self, path, mode, **kwargs)

    def _refuse(self, *args: Any, **kwargs: Any) -> None:
        raise PermissionError("av:// addresses are read-only: to change files, mount an overlay (av fs mount --mode overlay)")

    rm = rm_file = _rm = mkdir = makedirs = rmdir = touch = mv = cp_file = put_file = pipe_file = _refuse

    def invalidate_cache(self, path: str | None = None) -> None:
        for opened in self._opened.values():
            opened.close()
        self._opened.clear()
        super().invalidate_cache(path)


class AvFile(AbstractBufferedFile):  # type: ignore[misc]
    def _fetch_range(self, start: int, end: int) -> bytes:
        return bytes(self.fs.cat_file(self.path, start, end))


fsspec.register_implementation("av", AvFileSystem, clobber=True)
