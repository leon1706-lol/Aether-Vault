"""The processor version of every kernel in `kernels/av_kernels.cu`: what the GPU result is compared with, and what the
stand-in backend runs."""
from __future__ import annotations

import hashlib
import math
import struct
from typing import Any

F32_TO_F16, F32_TO_BF16, F16_TO_F32, BF16_TO_F32, F32_TO_I8, I8_TO_F32 = range(6)
WIDTHS = {F32_TO_F16: (4, 2), F32_TO_BF16: (4, 2), F16_TO_F32: (2, 4), BF16_TO_F32: (2, 4), F32_TO_I8: (4, 1), I8_TO_F32: (1, 4)}


def sha256_blocks(data: bytes, block: int) -> bytes:
    count = max(1, -(-len(data) // block))
    return b"".join(hashlib.sha256(data[i * block:(i + 1) * block]).digest() for i in range(count))


def ungroup(data: bytes, stride: int) -> bytes:
    out = bytearray(len(data))
    at = 0
    for lane in range(stride):
        count = len(range(lane, len(data), stride))
        out[lane::stride] = data[at:at + count]
        at += count
    return bytes(out)


def half_from_float(x: int) -> int:
    sign, exp, mant = (x >> 16) & 0x8000, (x >> 23) & 0xFF, x & 0x7FFFFF
    if exp == 0xFF:
        return sign | 0x7C00 | ((0x200 | (mant >> 13)) if mant else 0)
    e = exp - 127 + 15
    if e >= 31:
        return sign | 0x7C00
    if e <= 0:
        if e < -10:
            return sign
        mant |= 0x800000
        shift = 14 - e
        half, rem, mid = mant >> shift, mant & ((1 << shift) - 1), 1 << (shift - 1)
        return sign | (half + (rem > mid or (rem == mid and half & 1 == 1)))
    half, rem = (e << 10) | (mant >> 13), mant & 0x1FFF
    return sign | (half + (rem > 0x1000 or (rem == 0x1000 and half & 1 == 1)))


def float_from_half(h: int) -> int:
    sign, exp, mant = (h & 0x8000) << 16, (h >> 10) & 0x1F, h & 0x3FF
    if exp == 31:
        return sign | 0x7F800000 | (mant << 13)
    if exp == 0:
        if not mant:
            return sign
        e = -1
        while True:
            e += 1
            mant <<= 1
            if mant & 0x400:
                break
        return sign | ((127 - 15 - e) << 23) | ((mant & 0x3FF) << 13)
    return sign | ((exp + 112) << 23) | (mant << 13)


def bfloat_from_float(x: int) -> int:
    if x & 0x7F800000 == 0x7F800000 and x & 0x7FFFFF:
        return ((x >> 16) | 0x40) & 0xFFFF
    top, rem = x >> 16, x & 0xFFFF
    return (top + (rem > 0x8000 or (rem == 0x8000 and top & 1 == 1))) & 0xFFFF


def _f32(value: float) -> float:
    """`value` rounded to single precision, as the card's arithmetic does."""
    try:
        return float(struct.unpack("<f", struct.pack("<f", value))[0])
    except OverflowError:
        return math.copysign(math.inf, value)


def _int8(value: float) -> int:
    if value != value:
        return 0
    if value >= 127.0:
        return 127
    if value <= -128.0:
        return -128
    return int(round(value))  # ties to even


def convert(data: bytes, kind: int, scale: float = 1.0) -> bytes:
    source, _ = WIDTHS[kind]
    count = len(data) // source
    if kind == F32_TO_F16:
        return struct.pack(f"<{count}H", *(half_from_float(x) for x in struct.unpack(f"<{count}I", data[:count * 4])))
    if kind == F32_TO_BF16:
        return struct.pack(f"<{count}H", *(bfloat_from_float(x) for x in struct.unpack(f"<{count}I", data[:count * 4])))
    if kind == F16_TO_F32:
        return struct.pack(f"<{count}I", *(float_from_half(h) for h in struct.unpack(f"<{count}H", data[:count * 2])))
    if kind == BF16_TO_F32:
        return struct.pack(f"<{count}I", *(h << 16 for h in struct.unpack(f"<{count}H", data[:count * 2])))
    scale = _f32(scale)
    if kind == F32_TO_I8:
        return struct.pack(f"<{count}b", *(_int8(_f32(v / scale)) for v in struct.unpack(f"<{count}f", data[:count * 4])))
    return struct.pack(f"<{count}f", *(_f32(v * scale) for v in struct.unpack(f"<{count}b", data[:count])))


def normalize(data: bytes, mean: float, std: float) -> bytes:
    count = len(data) // 4
    mean, std = _f32(mean), _f32(std)
    values = struct.unpack(f"<{count}f", data[:count * 4])
    return struct.pack(f"<{count}f", *(_f32(_f32(v - mean) / std) if std else _f32(math.inf * _f32(v - mean)) for v in values))


def compare(a: bytes, b: bytes) -> int:
    return sum(x != y for x, y in zip(a, b)) + abs(len(a) - len(b))


def run(name: str, memory: Any, args: list[tuple[str, Any]]) -> None:
    """One kernel launch on the stand-in's memory; `args` as for the card, without the launch offset."""
    values = [value for _, value in args]
    if name == "av_sha256_blocks":
        data, total, block, count, out = values
        memory.write(out, sha256_blocks(memory.read(data, total), block)[:32 * count])
    elif name == "av_ungroup":
        source, out, n, stride = values
        memory.write(out, ungroup(memory.read(source, n), stride))
    elif name == "av_convert":
        source, out, count, kind, scale = values
        memory.write(out, convert(memory.read(source, count * WIDTHS[kind][0]), kind, scale))
    elif name == "av_normalize":
        source, out, count, mean, std = values
        memory.write(out, normalize(memory.read(source, count * 4), mean, std))
    elif name == "av_compare":
        a, b, n, out = values
        found = compare(memory.read(a, n), memory.read(b, n))
        memory.write(out, struct.pack("<I", (struct.unpack("<I", memory.read(out, 4))[0] + found) & 0xFFFFFFFF))
    else:
        raise KeyError(name)
