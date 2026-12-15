"""Golden chunk boundaries: the native content-defined chunker must cut the same seeded payloads at the same offsets on
every OS and build. The expected cuts are committed in tests/golden/chunk_boundaries.json; regenerate them deliberately
with `AV_REGEN_GOLDEN=1 pytest tests/test_golden_chunk_boundaries.py` (a changed boundary breaks cross-version dedup)."""
import hashlib
import json
import os
import random
from pathlib import Path

import pytest

aether_core = pytest.importorskip("aether_core")

GOLDEN = Path(__file__).parent / "golden" / "chunk_boundaries.json"
SIZES = {"tiny_4k": 4 * 1024, "small_100k": 100 * 1024, "one_chunk_1m": 1024 * 1024,
         "multi_8m": 8 * 1024 * 1024, "multi_24m": 24 * 1024 * 1024}


def _payload(size: int) -> bytes:
    return random.Random(0xA17C5EED + size).randbytes(size)


def _cuts(tmp_path: Path, name: str) -> list[list[int]]:
    path = tmp_path / f"{name}.bin"
    path.write_bytes(_payload(SIZES[name]))
    return [[c["offset"], c["size"]] for c in aether_core.chunk_and_hash_file(str(path))]


def test_regenerate_golden_when_asked(tmp_path):
    if os.environ.get("AV_REGEN_GOLDEN") != "1":
        pytest.skip("set AV_REGEN_GOLDEN=1 to rewrite tests/golden/chunk_boundaries.json")
    doc = {name: _cuts(tmp_path, name) for name in SIZES}
    GOLDEN.write_bytes((json.dumps(doc, indent=1) + "\n").encode())


@pytest.mark.parametrize("name", sorted(SIZES))
def test_cut_points_match_the_committed_golden(tmp_path, name):
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
    assert _cuts(tmp_path, name) == golden[name]


@pytest.mark.parametrize("name", sorted(SIZES))
def test_chunks_tile_the_file_and_hash_to_their_bytes(tmp_path, name):
    path = tmp_path / "f.bin"
    data = _payload(SIZES[name])
    path.write_bytes(data)
    chunks = aether_core.chunk_and_hash_file(str(path))
    assert sum(c["size"] for c in chunks) == len(data)
    for c in chunks:
        assert hashlib.sha256(data[c["offset"]:c["offset"] + c["size"]]).hexdigest() == c["hash"]
