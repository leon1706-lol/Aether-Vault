"""Builds avfltr.sys (unsigned) with the Visual C++ compiler and the Windows Driver Kit's headers and libraries.

The kit is taken from --wdk (the unpacked NuGet package Microsoft.Windows.WDK.x64, its `c` folder) or from an installed
kit. Nothing is installed or loaded. `--analyze` runs the compiler's static analysis and fails on any finding.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROGRAMS = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))


def newest(folder: Path) -> Path:
    found = sorted((p for p in folder.iterdir() if p.is_dir()), key=lambda p: [int(x) for x in p.name.split(".") if x.isdigit()])
    if not found:
        raise SystemExit(f"nothing in {folder}")
    return found[-1]


def tools() -> Path:
    roots = (PROGRAMS, Path(os.environ.get("ProgramFiles", r"C:\Program Files")))
    # the folder is the year up to 2022 and the major version (18) since
    found = [base for root in roots for base in (root / "Microsoft Visual Studio").glob("*/*/VC/Tools/MSVC") if base.is_dir()]
    if not found:
        raise SystemExit("the Visual Studio C++ tools are not installed")
    return max((newest(base) for base in found), key=lambda p: [int(x) for x in p.name.split(".") if x.isdigit()])


def commands(wdk: Path, out: Path, analyze: bool) -> list[list[str]]:
    msvc = tools()
    include = newest(wdk / "Include")
    library = newest(wdk / "Lib") / "km" / "x64"
    binary = msvc / "bin" / "Hostx64" / "x64"
    sdk = newest(PROGRAMS / "Windows Kits" / "10" / "Include") / "shared"
    compile_ = [str(binary / "cl.exe"), "/nologo", "/c", "/kernel", "/W4", "/WX", "/GS", "/Zp8", "/Gz", "/O2", "/Zi",
                "/D_AMD64_", "/D_WIN64", "/DNTDDI_VERSION=0x0A000008", "/D_WIN32_WINNT=0x0A00", "/DPOOL_NX_OPTIN=1",
                "/external:W0", f"/external:I{include / 'km'}", f"/external:I{sdk}", f"/external:I{include / 'km' / 'crt'}",
                f"/I{HERE}", f"/Fo{out / 'avfltr.obj'}", f"/Fd{out / 'avfltr.pdb'}", str(HERE / "avfltr.c")]
    if analyze:
        compile_[3:3] = ["/analyze", "/analyze:external-"]
    link = [str(binary / "link.exe"), "/nologo", "/DRIVER", "/SUBSYSTEM:NATIVE,10.00", "/ENTRY:GsDriverEntry", "/WX",
            "/INTEGRITYCHECK", "/NODEFAULTLIB", "/DEBUG", "/RELEASE", f"/OUT:{out / 'avfltr.sys'}", str(out / "avfltr.obj"),
            *(str(library / name) for name in ("ntoskrnl.lib", "hal.lib", "fltMgr.lib", "BufferOverflowFastFailK.lib",
                                               "ntstrsafe.lib"))]
    return [compile_, link]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wdk", default=str(PROGRAMS / "Windows Kits" / "10"), help="the kit folder with Include and Lib")
    parser.add_argument("--out", required=True, help="where the built files go")
    parser.add_argument("--analyze", action="store_true")
    args = parser.parse_args(argv)
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    for command in commands(Path(args.wdk).resolve(), out, args.analyze):
        done = subprocess.run(command, check=False)
        if done.returncode != 0:
            return done.returncode
    print(out / "avfltr.sys")
    return 0


if __name__ == "__main__":
    sys.exit(main())
