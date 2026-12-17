"""One logo source, every copy derived: edit development/brand/logo.svg, then run `python scripts/build_brand.py`.

`--check` fails when the SVG changed since the copies were last generated (a test runs it, so a stale copy cannot merge).
"""
from __future__ import annotations

import argparse
import hashlib
import struct
import subprocess
import sys
import tempfile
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
#: Browser tab icons, per site: the website, the docs and the web UI (Next serves `app/favicon.ico` itself).
ICON_DIRS = (ROOT / "website" / "assets", ROOT / "docs" / "assets")
ICON_COPIES = tuple(folder / name for folder in ICON_DIRS
                    for name in ("favicon.ico", "favicon.svg", "apple-touch-icon.png")) + (
    ROOT / "webui" / "src" / "app" / "favicon.ico", ROOT / "webui" / "src" / "app" / "apple-icon.png")
RENDERER = ROOT / "scripts" / "render_logo.cjs"
DESKTOP = ROOT / "desktop"


def digest(source: Path = SOURCE) -> str:
    return hashlib.sha256(source.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def ico(pngs: dict[int, bytes]) -> bytes:
    """A .ico holding PNG images as they are: header, one directory entry each, then the data."""
    offset = 6 + 16 * len(pngs)
    entries, body = b"", b""
    for size, data in pngs.items():
        entries += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(data), offset + len(body))
        body += data
    return struct.pack("<HHH", 0, 1, len(pngs)) + entries + body


def _render(source: Path, target: Path, size: int) -> None:
    _run(["node", str(RENDERER), str(source), str(target), str(size)], ROOT)


def build_icons(source: Path = SOURCE, copies: tuple[Path, ...] = ICON_COPIES) -> None:
    with tempfile.TemporaryDirectory() as folder:
        sizes = {}
        for size in (32, 48, 180):
            _render(source, Path(folder) / f"{size}.png", size)
            sizes[size] = (Path(folder) / f"{size}.png").read_bytes()
    for target in copies:
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.suffix == ".ico":
            target.write_bytes(ico({32: sizes[32], 48: sizes[48]}))
        elif target.suffix == ".svg":
            target.write_bytes(source.read_bytes().replace(b"\r\n", b"\n"))
        else:
            target.write_bytes(sizes[180])


def stale(source: Path = SOURCE, stamp: Path = STAMP,
          copies: tuple[Path, ...] = PNG_COPIES + ICON_COPIES) -> list[str]:
    """What is out of date: the stamp when the SVG changed, and any copy that does not exist."""
    problems = []
    if not stamp.exists() or stamp.read_text().strip() != digest(source):
        problems.append(stamp.name)
    problems.extend(p.as_posix() for p in copies if not p.exists())
    return problems


def _run(cmd: list[str], cwd: Path) -> None:
    subprocess.run(cmd, cwd=cwd, check=True, shell=sys.platform == "win32")


def build(source: Path = SOURCE, stamp: Path = STAMP, copies: tuple[Path, ...] = PNG_COPIES, icons: bool = True,
          favicons: tuple[Path, ...] = ICON_COPIES) -> None:
    for target in copies:
        target.parent.mkdir(parents=True, exist_ok=True)
        _render(source, target, 512 if target.name == "icon.png" else 1024)
    build_icons(source, favicons)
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
