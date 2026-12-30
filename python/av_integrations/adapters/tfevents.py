"""Reads TensorBoard event files: framed records with CRC-32C, each a protocol buffer. Only what a run needs
(scalars, text, hyperparameters) is decoded; nothing of TensorFlow is used."""
from __future__ import annotations

import struct
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any, BinaryIO

from av_plugin_sdk.errors import Damaged

MAX_RECORD = 64 * 1024 * 1024


def _table() -> list[int]:
    values = []
    for n in range(256):
        for _ in range(8):
            n = (n >> 1) ^ 0x82F63B78 if n & 1 else n >> 1
        values.append(n)
    return values


_CRC = _table()


def crc32c(data: bytes) -> int:
    crc = 0xFFFFFFFF
    table = _CRC
    for byte in data:
        crc = table[(crc ^ byte) & 0xFF] ^ (crc >> 8)
    return crc ^ 0xFFFFFFFF


def masked(data: bytes) -> int:
    crc = crc32c(data)
    return ((crc >> 15 | crc << 17) + 0xA282EAD8) & 0xFFFFFFFF


class Truncated(Exception):
    """The file ends inside a record: its writer stopped, or is still writing."""


def records(handle: BinaryIO, name: str) -> Iterator[bytes]:
    while True:
        header = handle.read(12)
        if not header:
            return
        if len(header) < 12:
            raise Truncated(name)
        length, check = struct.unpack("<QI", header)
        if masked(header[:8]) != check or length > MAX_RECORD:
            raise Damaged(f"{name} is not a TensorBoard event file, or a record in it is damaged")
        data = handle.read(length + 4)
        if len(data) < length + 4:
            raise Truncated(name)
        if masked(data[:length]) != struct.unpack("<I", data[length:])[0]:
            raise Damaged(f"a record in {name} is damaged")
        yield data[:length]


def _varint(data: bytes, at: int) -> tuple[int, int]:
    value = 0
    for shift in range(0, 70, 7):
        if at >= len(data):
            break
        byte = data[at]
        at += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, at
    raise Damaged("a number in an event record has no end")


def fields(data: bytes) -> Iterator[tuple[int, int, Any]]:
    """`(field number, wire type, value)`: an int for type 0, bytes for types 1, 2 and 5."""
    at = 0
    while at < len(data):
        key, at = _varint(data, at)
        number, wire = key >> 3, key & 7
        if wire == 0:
            value, at = _varint(data, at)
            yield number, wire, value
            continue
        if wire == 2:
            size, at = _varint(data, at)
        elif wire in (1, 5):
            size = 8 if wire == 1 else 4
        else:
            raise Damaged("an event record uses an encoding this reader does not know")
        if size > len(data) - at:
            raise Damaged("an event record is cut short")
        yield number, wire, data[at:at + size]
        at += size


def _text(data: bytes) -> str:
    return data.decode("utf-8", "replace")


def _map(data: bytes) -> dict[int, Any]:
    """The last value of every field, for messages without repeated fields."""
    return {number: value for number, _, value in fields(data)}


# TensorFlow's numbers for the tensor types a scalar or text can have
_FLOAT, _DOUBLE, _INT32, _STRING, _INT64, _BOOL = 1, 2, 3, 7, 9, 10


def _tensor(data: bytes) -> tuple[list[float], list[str]]:
    """(numbers, strings) of a TensorProto; other types give neither."""
    kind, content, numbers, strings = 0, b"", [], []
    for number, wire, value in fields(data):
        if number == 1:
            kind = value
        elif number == 4:
            content = value
        elif number == 5:  # float_val, packed or single
            numbers += [n for (n,) in struct.iter_unpack("<f", value[:len(value) // 4 * 4])]
        elif number == 6:
            numbers += [n for (n,) in struct.iter_unpack("<d", value[:len(value) // 8 * 8])]
        elif number in (7, 10, 11):  # int_val, int64_val, bool_val
            at = 0
            if wire == 0:
                numbers.append(float(value))
            while wire == 2 and at < len(value):
                item, at = _varint(value, at)
                numbers.append(float(item))
        elif number == 8:
            strings.append(_text(value))
    layout = {_FLOAT: "<f", _DOUBLE: "<d", _INT32: "<i", _INT64: "<q", _BOOL: "<?"}.get(kind)
    if content and layout:
        size = struct.calcsize(layout)
        numbers += [float(n) for (n,) in struct.iter_unpack(layout, content[:len(content) // size * size])]
    return numbers, strings


def _hparams(content: bytes) -> dict[str, Any]:
    start = _map(content).get(3)  # HParamsPluginData.session_start_info
    result: dict[str, Any] = {}
    for number, _, entry in fields(start or b""):
        if number != 1:
            continue
        pair = _map(entry)
        value = _map(pair.get(2, b""))
        if 2 in value:
            result[_text(pair.get(1, b""))] = struct.unpack("<d", value[2])[0]
        elif 3 in value:
            result[_text(pair.get(1, b""))] = _text(value[3])
        elif 4 in value:
            result[_text(pair.get(1, b""))] = bool(value[4])
    return result


@dataclass
class Logs:
    """What the event files of one run hold, added file by file in the order they were written."""

    scalars: dict[str, dict[int, tuple[float, float]]] = field(default_factory=dict)  # tag -> step -> (value, time)
    texts: dict[str, str] = field(default_factory=dict)
    hparams: dict[str, Any] = field(default_factory=dict)
    images: dict[str, int] = field(default_factory=dict)
    plugins: dict[str, str] = field(default_factory=dict)  # tag -> plugin, named only in a tag's first record
    first: float = 0.0
    last: float = 0.0

    def add(self, event: bytes) -> None:
        try:
            self._add(event)
        except (TypeError, AttributeError, struct.error) as error:  # a field of another type than the format names
            raise Damaged("an event record has another form than expected") from error

    def _add(self, event: bytes) -> None:
        parsed = _map(event)
        time = struct.unpack("<d", parsed[1])[0] if 1 in parsed else 0.0
        step = parsed.get(2, 0)
        step = step - (1 << 64) if step >= 1 << 63 else step
        if time:
            self.first, self.last = min(self.first or time, time), max(self.last, time)
        for number, _, value in fields(parsed.get(5, b"")):
            if number == 1:
                self._value(value, step, time)

    def _value(self, data: bytes, step: int, time: float) -> None:
        value = _map(data)
        tag = _text(value.get(1, b""))
        metadata = _map(value.get(9, b""))
        plugin = _map(metadata.get(1, b""))
        if plugin.get(1):
            self.plugins[tag] = _text(plugin[1])
        kind = self.plugins.get(tag, "")
        if kind == "hparams":
            self.hparams.update(_hparams(plugin.get(2, b"")))
        elif 2 in value:  # simple_value
            self.scalars.setdefault(tag, {})[step] = (struct.unpack("<f", value[2])[0], time)
        elif 4 in value:
            self.images[tag] = self.images.get(tag, 0) + 1
        elif 8 in value:
            numbers, strings = _tensor(value[8])
            if kind == "text" and strings:
                self.texts[tag] = "\n".join(strings)
            elif kind == "scalars" and len(numbers) == 1:
                self.scalars.setdefault(tag, {})[step] = (numbers[0], time)
