"""Fixture generators shared across bench_*.py scripts.

Wraps av_areas.system.service.speedcheck's existing fixture constants/builders (single source of truth for
those stays in speedcheck.py, which is scoped to av's own internal hot-path probes) and
adds constants specific to cross-tool benchmarking that don't belong there.
"""

import functools
import json
import random
import struct
from pathlib import Path

from av_areas.system.service.speedcheck import (  # noqa: F401 — re-exported for bench_*.py scripts
    CLI_CODE_FILE_COUNT,
    CLI_CODE_FILE_SIZE,
    CLI_LARGE_FILE_COUNT,
    CLI_LARGE_FILE_SIZE,
    populate_cli_fixture,
)

# "Small tier" per user direction — not literal GB, to stay practical to generate/run in a
# dev sandbox. Headline framing is "Nx faster at every size tested," not a specific GB claim.
HASH_BENCH_FILE_SIZES_MB = [10, 50, 100, 200]

STORAGE_CURVE_COMMIT_COUNT = 6
SAFETENSORS_LAYER_COUNT = 4
SAFETENSORS_LAYER_SIZE_MB = 5


@functools.lru_cache(maxsize=16)
def bf16_weights(size: int, seed: int) -> bytes:
    """`size` bytes of seeded bf16 weights drawn from N(0, 0.02): the byte statistics of a real checkpoint (an
    exponent that barely varies, noise in the mantissa), so a storage comparison cannot be won by constant data."""
    count = size // 2
    try:
        import numpy as np

        values = (np.random.default_rng(seed).standard_normal(count) * 0.02).astype(np.float32)
        return (values.view(np.uint32) >> 16).astype("<u2").tobytes()
    except ImportError:
        rng = random.Random(seed)
        packed = struct.pack(f"<{count}f", *(rng.gauss(0.0, 0.02) for _ in range(count)))
        out = bytearray(size)
        out[0::2], out[1::2] = packed[2::4], packed[3::4]
        return bytes(out)


def make_large_file(path: Path, size_mb: int) -> None:
    chunk = b"\xab" * (1024 * 1024)
    with open(path, "wb") as f:
        for _ in range(size_mb):
            f.write(chunk)


def dir_size_bytes(path: Path) -> int:
    if not path.is_dir():
        return 0
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())


def make_safetensors(path: Path, layer_contents: dict[str, bytes]) -> None:
    """Builds a minimal, real, valid safetensors file: 8-byte LE header length + JSON
    header + raw tensor bytes. Same format as tests/test_core.py's `_make_safetensors`
    helper, so `aether_core.split_and_hash_safetensors` parses it exactly as it would a
    real checkpoint.
    """
    header = {}
    offset = 0
    blobs = []
    for name, data in layer_contents.items():
        header[name] = {"dtype": "U8", "shape": [len(data)], "data_offsets": [offset, offset + len(data)]}
        offset += len(data)
        blobs.append(data)
    header_bytes = json.dumps(header).encode("utf-8")
    path.write_bytes(struct.pack("<Q", len(header_bytes)) + header_bytes + b"".join(blobs))


def make_finetune_step_safetensors(path: Path, step: int) -> None:
    """Writes a checkpoint for fine-tune step `step`: every `backbone.layer_i` is
    byte-identical across steps; only `classifier_head`'s bytes change -- exactly the
    scenario layer-level dedup exists for.
    """
    layer_size = SAFETENSORS_LAYER_SIZE_MB * 1024 * 1024
    # Every layer has its own seed, so no two layers (or steps of the head) can collide into one CAS object.
    layers = {f"backbone.layer_{i}": bf16_weights(layer_size, 1000 + i) for i in range(SAFETENSORS_LAYER_COUNT - 1)}
    layers["classifier_head"] = bf16_weights(layer_size, 5000 + step)
    make_safetensors(path, layers)
