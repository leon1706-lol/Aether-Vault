"""One logo source, every copy derived: edit development/brand/logo.svg, then run `python scripts/build_brand.py`.

`--check` fails when the SVG changed since the copies were last generated (a test runs it, so a stale copy cannot merge).
"""
from __future__ import annotations

import argparse
import hashlib
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "development" / "brand" / "logo.svg"
STAMP = ROOT / "development" / "brand" / "logo.svg.sha256"
PNG_COPIES = (
    ROOT / "development" / "logo.png",
    ROOT / "website" / "assets" / "logo.png",
    ROOT / "docs" / "assets" / "logo.png",
    ROOT / "webui" / "public" / "logo.png",
    ROOT / "webui" / "src" / "app" / "icon.png",
)
RENDERER = ROOT / "scripts" / "render_logo.cjs"
DESKTOP = ROOT / "desktop"


def digest(source: Path = SOURCE) -> str:
    return hashlib.sha256(source.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def stale(source: Path = SOURCE, stamp: Path = STAMP, copies: tuple[Path, ...] = PNG_COPIES) -> list[str]:
    """What is out of date: the stamp when the SVG changed, and any copy that does not exist."""
    problems = []
    if not stamp.exists() or stamp.read_text().strip() != digest(source):
        problems.append(stamp.name)
    problems.extend(p.as_posix() for p in copies if not p.exists())
    return problems


def _run(cmd: list[str], cwd: Path) -> None:
    subprocess.run(cmd, cwd=cwd, check=True, shell=sys.platform == "win32")


def build(source: Path = SOURCE, stamp: Path = STAMP, copies: tuple[Path, ...] = PNG_COPIES, icons: bool = True) -> None:
    for target in copies:
        target.parent.mkdir(parents=True, exist_ok=True)
        _run(["node", str(RENDERER), str(source), str(target), "512" if target.name == "icon.png" else "1024"], ROOT)
    if icons:
        _run(["npx", "tauri", "icon", str(copies[0])], DESKTOP)
    stamp.write_bytes((digest(source) + "\n").encode())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="exit 1 when copies are out of date; write nothing")
    args = parser.parse_args(argv)
    if args.check:
        problems = stale()
        for item in problems:
            print(f"stale: {item}")
        return 1 if problems else 0
    build()
    print("logo copies regenerated")
    return 0


if __name__ == "__main__":
    sys.exit(main())
