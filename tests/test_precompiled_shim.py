"""The checked-in Windows fallback shim is exactly the binary whose hash is recorded next to it."""
import hashlib
from pathlib import Path

PRE = Path(__file__).resolve().parents[1] / "src" / "launcher" / "precompiled"


def test_precompiled_shim_matches_its_recorded_hash():
    recorded = (PRE / "av_shim_win32.exe.sha256").read_text(encoding="utf-8").split()
    assert recorded[1] == "av_shim_win32.exe"
    assert hashlib.sha256((PRE / "av_shim_win32.exe").read_bytes()).hexdigest() == recorded[0]
