"""Rebuilds the AV Driver's `av_kernels.ptx` from `av_kernels.cu` in a container (clang's NVPTX backend; no CUDA toolkit).

    python scripts/build_gpu_kernels.py            # writes the PTX and its checksums
    python scripts/build_gpu_kernels.py --check    # rebuilds and fails when the committed PTX is not what the source gives
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent / "packaging" / "aether-vault-driver" / "av_driver" / "accel" / "kernels"
IMAGE = "ubuntu:24.04"
# PTX ISA 6.0 for sm_70 (Volta): every later card compiles it.
BUILD = ("apt-get update -qq >/dev/null && DEBIAN_FRONTEND=noninteractive apt-get install -qq -y clang-18 >/dev/null && "
         "clang-18 -x cuda --cuda-device-only --cuda-gpu-arch=sm_70 -nocudainc -nocudalib -S -O3 -ffp-contract=off "
         "-fno-fast-math -o /tmp/k.ptx /src/av_kernels.cu && cat /tmp/k.ptx")


def compile_ptx() -> bytes:
    run = subprocess.run(["docker", "run", "--rm", "-v", f"{HERE}:/src:ro", IMAGE, "sh", "-c", BUILD], capture_output=True, check=True)
    return run.stdout.replace(b"\r\n", b"\n")


def checksums(ptx: bytes) -> dict[str, str]:
    source = (HERE / "av_kernels.cu").read_bytes().replace(b"\r\n", b"\n")
    return {"source_sha256": hashlib.sha256(source).hexdigest(), "ptx_sha256": hashlib.sha256(ptx).hexdigest()}


def main(argv: list[str]) -> int:
    ptx = compile_ptx()
    if "--check" in argv:
        recorded = json.loads((HERE / "checksums.json").read_text(encoding="utf-8"))
        if recorded != checksums(ptx):
            print("av_kernels.ptx is stale: run python scripts/build_gpu_kernels.py", file=sys.stderr)
            return 1
        return 0
    (HERE / "av_kernels.ptx").write_bytes(ptx)
    (HERE / "checksums.json").write_bytes((json.dumps(checksums(ptx), indent=2) + "\n").encode("utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
