"""`.zip` and plain `.tar` files shown as folders. The index is read when the folder is first opened; reading one member
fetches only the pieces it lies in. Compressed archives as a whole (`.tar.gz`) stay plain files: they cannot be read from
the middle."""
from __future__ import annotations

import io
import json
import struct
import tarfile
import threading
import zipfile
import zlib
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO

from av_driver.core.files import atomic_write_json, driver_home
from av_driver.errors import DriverError
from av_driver.rules import archive
from av_sdk.storage import FileEntry

SUFFIXES = (".zip", ".tar")
FOLDER = ".contents"
RESTART = 4 << 20  # a compressed member remembers where it was this often, so going back does not start over
STEP = 64 << 10
ReadAt = Callable[[FileEntry, int, int], bytes]  # verified bytes of the archive file


@dataclass(frozen=True)
class Member:
    parts: tuple[str, ...]
    start: int  # zip: of the local header; tar: of the data
    stored: int
    size: int
    method: int  # zipfile.ZIP_STORED or ZIP_DEFLATED
    crc: int | None  # None: tar, which has none for data


@dataclass
class Index:
    members: dict[tuple[str, ...], Member] = field(default_factory=dict)
    folders: dict[tuple[str, ...], list[str]] = field(default_factory=lambda: {(): []})


def is_archive(path: str) -> bool:
    return path.lower().endswith(SUFFIXES)


def from_stored(rows: object) -> list[Member] | None:
    """The members of a stored index, or None when anything in it is not as it should be: the archive is then read itself,
    which also says what is wrong with it."""
    if not isinstance(rows, list) or len(rows) > archive.MEMBERS:
        return None
    found = []
    for row in rows:
        if not isinstance(row, list) or len(row) != 6 or not isinstance(row[0], str):
            return None
        name, start, stored, size, method, crc = row
        numbers = [start, stored, size, *([] if crc is None else [crc])]
        if not all(type(n) is int and n >= 0 for n in numbers) or method not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            return None
        parts = tuple(name.split("/"))
        if not archive.safe_name(parts):
            return None
        found.append(Member(parts, start, stored, size, method, crc))
    return found


def saved_path(digest: str) -> Path:
    return driver_home() / "cache" / "archives" / f"{digest}.json"


def save(digest: str, index: Index) -> None:
    """Keeps an index built from the archive itself (`av driver cache warm --archives`), in the form a commit stores it."""
    rows = [["/".join(m.parts), m.start, m.stored, m.size, m.method, m.crc] for m in index.members.values()]
    atomic_write_json(saved_path(digest), {"members": rows})


def saved(digest: str) -> object:
    """The rows `save` kept for this archive, unchecked, or None."""
    try:
        return json.loads(saved_path(digest).read_bytes())["members"]
    except (OSError, ValueError, KeyError, TypeError):
        return None


class _File(io.RawIOBase):
    def __init__(self, read: ReadAt, entry: FileEntry) -> None:
        self._read, self._entry, self._at = read, entry, 0

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self._at

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        self._at = offset + (0 if whence == io.SEEK_SET else self._at if whence == io.SEEK_CUR else self._entry.size)
        return self._at

    def readinto(self, buffer: object) -> int:
        view = memoryview(buffer)  # type: ignore[arg-type]
        data = self._read(self._entry, self._at, len(view)) if 0 <= self._at < self._entry.size else b""
        view[:len(data)] = data
        self._at += len(data)
        return len(data)


class Archives:
    def __init__(self, read: ReadAt, stored: Callable[[FileEntry], object] = lambda _entry: None) -> None:
        self._read, self._stored = read, stored
        self._indexes: dict[str, Index] = {}
        self._starts: dict[tuple[str, tuple[str, ...]], int] = {}  # where a zip member's data begins
        self._inflated: dict[tuple[str, tuple[str, ...]], list[tuple[int, int, object, int]]] = {}  # (out, in, decompressor, crc)
        self._lock = threading.Lock()

    def index(self, entry: FileEntry) -> Index:
        with self._lock:
            found = self._indexes.get(entry.hash)
        if found is None:
            found = self._build(entry)
            with self._lock:
                self._indexes[entry.hash] = found
        return found

    def _build(self, entry: FileEntry) -> Index:
        source = io.BufferedReader(_File(self._read, entry), STEP)
        try:
            members = from_stored(self._stored(entry))
            if members is None:
                members = self._zip(source) if entry.path.lower().endswith(".zip") else self._tar(source)
        except (zipfile.BadZipFile, tarfile.TarError, OSError, ValueError, EOFError, struct.error, NotImplementedError,
                RuntimeError, OverflowError, KeyError, IndexError) as error:
            if isinstance(error, DriverError):
                raise
            raise DriverError("validation", f"'{entry.path}' is not a readable archive: {error}") from error
        problem = archive.problem([(m.start, m.stored, m.size) for m in members], entry.size)
        if problem:
            raise DriverError("validation", f"'{entry.path}' is not shown as a folder: {problem}")
        index = Index()
        for member in members:
            if member.parts in index.members or member.parts in index.folders:
                raise DriverError("validation", f"'{entry.path}' is not shown as a folder: a name appears twice")
            for depth in range(len(member.parts)):
                folder, name = member.parts[:depth], member.parts[depth]
                if folder in index.members:
                    raise DriverError("validation", f"'{entry.path}' is not shown as a folder: a name is a file and a folder")
                listed = index.folders.setdefault(folder, [])
                if name not in listed:
                    listed.append(name)
            index.members[member.parts] = member
        return index

    def _zip(self, source: IO[bytes]) -> list[Member]:
        found = []
        with zipfile.ZipFile(source) as opened:
            if len(opened.infolist()) > archive.MEMBERS:
                raise DriverError("validation", f"the archive has more than {archive.MEMBERS} members")
            for info in opened.infolist():
                if info.is_dir():
                    continue
                parts = tuple(info.filename.split("/"))
                if not archive.safe_name(parts):
                    raise DriverError("validation", f"the archive holds a name that would leave its folder: {info.filename!r}")
                if info.flag_bits & 1:
                    raise DriverError("validation", "the archive has encrypted members")
                if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                    raise DriverError("validation", "the archive uses a compression other than deflate")
                found.append(Member(parts, info.header_offset, info.compress_size, info.file_size, info.compress_type, info.CRC))
        return found

    def _tar(self, source: IO[bytes]) -> list[Member]:
        found = []
        with tarfile.open(fileobj=source, mode="r:") as opened:
            for info in opened:
                if not info.isreg():  # links, devices and folders are not shown
                    continue
                parts = tuple(p for p in info.name.split("/") if p != ".")
                if not archive.safe_name(parts):
                    raise DriverError("validation", f"the archive holds a name that would leave its folder: {info.name!r}")
                if info.sparse is not None:
                    raise DriverError("validation", "the archive has sparse members")
                found.append(Member(parts, info.offset_data, info.size, info.size, zipfile.ZIP_STORED, None))
                if len(found) > archive.MEMBERS:
                    raise DriverError("validation", f"the archive has more than {archive.MEMBERS} members")
        return found

    def _data_start(self, entry: FileEntry, member: Member) -> int:
        if member.crc is None:
            return member.start
        key = (entry.hash, member.parts)
        start = self._starts.get(key)
        if start is None:
            header = self._read(entry, member.start, 30)
            if len(header) < 30 or header[:4] != b"PK\x03\x04":
                raise DriverError("validation", f"'{entry.path}' is damaged: a member has no local header")
            name, extra = struct.unpack("<HH", header[26:30])
            start = self._starts[key] = member.start + 30 + name + extra
        return start

    def read(self, entry: FileEntry, member: Member, offset: int, length: int) -> bytes:
        length = max(0, min(length, member.size - offset))
        if not length:
            return b""
        start = self._data_start(entry, member)
        if member.method == zipfile.ZIP_STORED:
            data = self._read(entry, start + offset, length)
            if member.crc is not None and length == member.size:
                self._checksum(entry, member, zlib.crc32(data))
            return data
        return self._inflate(entry, member, start, offset, length)

    def _checksum(self, entry: FileEntry, member: Member, found: int) -> None:
        """The zip's own CRC, checked whenever a member has been seen from its first byte to its last."""
        if found != member.crc:
            raise DriverError("validation", f"'{entry.path}' is damaged: {'/'.join(member.parts)} does not match its checksum")

    def _inflate(self, entry: FileEntry, member: Member, start: int, offset: int, length: int) -> bytes:
        key = (entry.hash, member.parts)
        with self._lock:
            points = self._inflated.setdefault(key, [(0, 0, zlib.decompressobj(-15), 0)])
            done, taken, state, crc = max((p for p in points if p[0] <= offset), key=lambda p: p[0])
            stream = state.copy()  # type: ignore[attr-defined]
        out = bytearray()
        while done < offset + length:
            chunk = stream.unconsumed_tail
            if not chunk:
                chunk = self._read(entry, start + taken, min(STEP, member.stored - taken))
                taken += len(chunk)
            try:
                block = stream.decompress(chunk, STEP)
            except zlib.error as error:
                raise DriverError("validation", f"'{entry.path}' is damaged: {error}") from error
            if not block and not stream.unconsumed_tail and (not chunk or stream.eof):
                raise DriverError("validation", f"'{entry.path}' is damaged: a member ends early")
            if done + len(block) > offset:
                out += block[max(0, offset - done):offset + length - done]
            done += len(block)
            crc = zlib.crc32(block, crc)
            if done == member.size and block:
                self._checksum(entry, member, crc)
            if not stream.unconsumed_tail:
                with self._lock:
                    if done - points[-1][0] >= RESTART:
                        points.append((done, taken, stream.copy(), crc))
        return bytes(out)
