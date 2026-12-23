"""Tensor names, types and shapes from the header piece of a GGUF file (the bytes before the first tensor)."""
from __future__ import annotations

import struct

MAGIC = b"GGUF"
TYPES = ("F32", "F16", "Q4_0", "Q4_1", None, None, "Q5_0", "Q5_1", "Q8_0", "Q8_1", "Q2_K", "Q3_K", "Q4_K", "Q5_K", "Q6_K", "Q8_K",
         "IQ2_XXS", "IQ2_XS", "IQ3_XXS", "IQ1_S", "IQ4_NL", "IQ3_S", "IQ2_S", "IQ4_XS", "I8", "I16", "I32", "I64", "F64", "IQ1_M",
         "BF16")
_FIXED = {0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 4, 7: 1, 10: 8, 11: 8, 12: 8}  # metadata value type -> bytes
_STRING, _ARRAY = 8, 9


class _Reader:
    def __init__(self, data: bytes) -> None:
        self.data, self.at = data, 0

    def take(self, count: int) -> bytes:
        if count < 0 or count > len(self.data) - self.at:
            raise ValueError("GGUF header is cut short")
        self.at += count
        return self.data[self.at - count:self.at]

    def number(self, code: str) -> int:
        return int(struct.unpack(code, self.take(struct.calcsize(code)))[0])

    def text(self) -> str:
        return self.take(self.number("<Q")).decode("utf-8")

    def skip(self, kind: int, depth: int = 0) -> None:
        if depth > 4:
            raise ValueError("GGUF metadata is nested too deeply")
        if kind == _STRING:
            self.take(self.number("<Q"))
        elif kind == _ARRAY:
            element, count = self.number("<I"), self.number("<Q")
            if element in _FIXED:
                self.take(count * _FIXED[element])
                return
            for _ in range(count):  # each element takes at least 8 bytes, so a false count ends at the header's end
                self.skip(element, depth + 1)
        elif kind in _FIXED:
            self.take(_FIXED[kind])
        else:
            raise ValueError(f"unknown GGUF value type {kind}")


def tensors(header: bytes) -> dict[str, tuple[str, list[int]]]:
    """{name: (type, shape)}; ValueError when `header` is not a complete GGUF header."""
    reader = _Reader(header)
    if reader.take(4) != MAGIC or reader.number("<I") not in (2, 3):
        raise ValueError("not a GGUF header")
    count, keys = reader.number("<Q"), reader.number("<Q")
    for _ in range(keys):
        reader.text()
        reader.skip(reader.number("<I"))
    found: dict[str, tuple[str, list[int]]] = {}
    for _ in range(count):
        name = reader.text()
        dims = reader.number("<I")
        if dims > 4:
            raise ValueError("GGUF tensor has too many dimensions")
        shape = [reader.number("<Q") for _ in range(dims)]
        kind = reader.number("<I")
        reader.number("<Q")
        found[name] = ((TYPES[kind] if kind < len(TYPES) else None) or f"type{kind}", shape)
    return found
