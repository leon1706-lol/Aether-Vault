"""Tensor names, types and shapes from the header piece of a GGUF file (the bytes before the first tensor)."""
from __future__ import annotations

import struct

MAGIC = b"GGUF"
# id -> (name, elements per block, bytes per block), as ggml lays tensors out
TYPES = {0: ("F32", 1, 4), 1: ("F16", 1, 2), 2: ("Q4_0", 32, 18), 3: ("Q4_1", 32, 20), 6: ("Q5_0", 32, 22), 7: ("Q5_1", 32, 24),
         8: ("Q8_0", 32, 34), 9: ("Q8_1", 32, 40), 10: ("Q2_K", 256, 84), 11: ("Q3_K", 256, 110), 12: ("Q4_K", 256, 144),
         13: ("Q5_K", 256, 176), 14: ("Q6_K", 256, 210), 15: ("Q8_K", 256, 292), 16: ("IQ2_XXS", 256, 66), 17: ("IQ2_XS", 256, 74),
         18: ("IQ3_XXS", 256, 98), 19: ("IQ1_S", 256, 50), 20: ("IQ4_NL", 32, 18), 21: ("IQ3_S", 256, 110), 22: ("IQ2_S", 256, 82),
         23: ("IQ4_XS", 256, 136), 24: ("I8", 1, 1), 25: ("I16", 1, 2), 26: ("I32", 1, 4), 27: ("I64", 1, 8), 28: ("F64", 1, 8),
         29: ("IQ1_M", 256, 56), 30: ("BF16", 1, 2), 34: ("TQ1_0", 256, 54), 35: ("TQ2_0", 256, 66), 39: ("MXFP4", 32, 17),
         40: ("NVFP4", 64, 36), 41: ("Q1_0", 128, 18)}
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


def data_bytes(kind: int, shape: list[int]) -> int | None:
    """Bytes of a tensor's data, or None for a type this build does not know or a shape that is not whole blocks."""
    known = TYPES.get(kind)
    if known is None or (shape and shape[0] % known[1]):
        return None
    elements = 1
    for dim in shape:
        elements *= dim
    return elements // known[1] * known[2]


def layout(header: bytes) -> tuple[int, int, list[tuple[str, int, list[int], int]]]:
    """(where the tensor list ends, alignment, [(name, type id, shape, offset in the data)]); ValueError when `header`
    is not a complete GGUF header."""
    reader = _Reader(header)
    if reader.take(4) != MAGIC or reader.number("<I") not in (2, 3):
        raise ValueError("not a GGUF header")
    count, keys = reader.number("<Q"), reader.number("<Q")
    alignment = 32
    for _ in range(keys):
        key, kind = reader.text(), reader.number("<I")
        if key == "general.alignment" and kind == 4:
            alignment = reader.number("<I")
        else:
            reader.skip(kind)
    found = []
    for _ in range(count):
        name = reader.text()
        dims = reader.number("<I")
        if dims > 4:
            raise ValueError("GGUF tensor has too many dimensions")
        shape = [reader.number("<Q") for _ in range(dims)]
        found.append((name, reader.number("<I"), shape, reader.number("<Q")))
    return reader.at, alignment, found


def type_name(kind: int) -> str:
    return TYPES[kind][0] if kind in TYPES else f"type{kind}"


def tensors(header: bytes) -> dict[str, tuple[str, list[int]]]:
    """{name: (type, shape)}."""
    return {name: (type_name(kind), shape) for name, kind, shape, _offset in layout(header)[2]}
