"""Messages between peers: a four-byte length and a JSON header. A header with `body` is followed by length-prefixed
blocks and an empty one that ends them."""
from __future__ import annotations

import json
import struct
from collections.abc import Iterator
from typing import IO, Any

from av_driver.errors import DriverError

HEADER_LIMIT = 256 * 1024
BLOCK = 1 << 20


def send(stream: IO[bytes], header: dict[str, Any], body: Iterator[bytes] | None = None) -> None:
    data = json.dumps(header).encode()
    stream.write(struct.pack(">I", len(data)) + data)
    if body is not None:
        for block in body:
            for start in range(0, len(block), BLOCK):
                piece = block[start:start + BLOCK]
                stream.write(struct.pack(">I", len(piece)) + piece)
        stream.write(struct.pack(">I", 0))
    stream.flush()


def _exactly(stream: IO[bytes], length: int) -> bytes:
    out = bytearray()
    while len(out) < length:
        piece = stream.read(length - len(out))
        if not piece:
            raise DriverError("unavailable_offline", "the peer closed the connection")
        out += piece
    return bytes(out)


def receive(stream: IO[bytes]) -> dict[str, Any]:
    (length,) = struct.unpack(">I", _exactly(stream, 4))
    if length > HEADER_LIMIT:
        raise DriverError("validation", "the peer's message is too large")
    try:
        header = json.loads(_exactly(stream, length))
    except ValueError as exc:
        raise DriverError("validation", "the peer's message is not JSON") from exc
    if not isinstance(header, dict):
        raise DriverError("validation", "the peer's message is not an object")
    return header


def blocks(stream: IO[bytes], limit: int) -> Iterator[bytes]:
    """The body after a header, at most `limit` bytes: a peer that sends more is cut off."""
    total = 0
    while True:
        (length,) = struct.unpack(">I", _exactly(stream, 4))
        if length == 0:
            return
        total += length
        if length > BLOCK or total > limit:
            raise DriverError("validation", "the peer sends more than asked for")
        yield _exactly(stream, length)
