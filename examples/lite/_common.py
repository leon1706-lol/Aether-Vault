"""Shared by the examples: run `av`, make a small model file, work in a throwaway folder."""
import json
import os
import struct
import subprocess
import sys
import tempfile
from pathlib import Path


def workdir() -> Path:
    """The folder given as the first argument, or a new temporary one; the example runs inside it."""
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(tempfile.mkdtemp(prefix="av-example-"))
    path.mkdir(parents=True, exist_ok=True)
    os.chdir(path)
    return path


def av(*args: str) -> str:
    print("$ av " + " ".join(args))
    result = subprocess.run([sys.executable, "-m", "av_cli.main", *args], capture_output=True, encoding="utf-8",
                            errors="replace")
    print(result.stdout + result.stderr, end="")
    if result.returncode:
        raise SystemExit(result.returncode)
    return result.stdout


def av_json(*args: str) -> dict:
    return json.loads(av("--output", "json", *args).strip().splitlines()[-1])["data"]


def safetensors(path: str, changed: int = 0, tensors: int = 4, floats: int = 2000) -> None:
    """A valid safetensors file; `changed` alters that many of its tensors."""
    header, blobs, offset = {}, [], 0
    for i in range(tensors):
        blob = struct.pack(f"<{floats}f", *[float(i + (1 if i < changed else 0))] * floats)
        header[f"layers.{i}.weight"] = {"dtype": "F32", "shape": [floats], "data_offsets": [offset, offset + len(blob)]}
        blobs.append(blob)
        offset += len(blob)
    head = json.dumps(header).encode()
    Path(path).write_bytes(struct.pack("<Q", len(head)) + head + b"".join(blobs))
