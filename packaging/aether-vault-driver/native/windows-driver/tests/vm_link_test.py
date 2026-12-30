"""Run INSIDE a disposable Windows test machine, as administrator, with avfltr.sys installed (see vm_test.py).

    python vm_link_test.py

Tries to lead the filter's opening elsewhere by putting a link where a verified copy was, and prints what a reader got
for each; reading anything else fails the run. Also checks who can do that at all: a further local user (AVFLTR_USER, AVFLTR_PASSWORD) must not be able to
write into the folder that holds the copies.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path

from av_driver import kernel_windows
from av_driver.core.files import make_private

COPY, OTHER, MOUNT = b"verified copy!", b"somewhere else", b"from the mount"


def read(path: Path) -> str:
    try:
        data = path.read_bytes()
    except OSError as error:
        return f"refused ({error.winerror})"  # type: ignore[attr-defined,unused-ignore]
    return {COPY: "copy", OTHER: "OTHER", MOUNT: "mount"}.get(data, "UNKNOWN")


def mklink(*args: str) -> None:
    subprocess.run(["cmd", "/c", "mklink", *args], check=True, capture_output=True)


def file_link(flag: list[str]) -> Callable[[Path, Path], None]:
    def swap(copy: Path, other: Path) -> None:
        copy.unlink()
        mklink(*flag, str(copy), str(other / copy.name))
    return swap


def folder_link(copy: Path, other: Path) -> None:
    folder = copy.parent
    folder.rename(folder.with_name("moved"))
    mklink("/J", str(folder), str(other))


def mount_point(copy: Path, other: Path) -> None:
    """The folder of the copy becomes a mount point of the system volume, with the same path below it."""
    folder = copy.parent
    folder.rename(folder.with_name("moved"))
    volume = subprocess.run(["mountvol", os.environ["SystemDrive"] + "\\", "/L"], check=True, capture_output=True,
                            text=True).stdout.strip()
    mklink("/J", str(folder), volume + str(other)[3:])


CASES: dict[str, Callable[[Path, Path], None]] = {
    "hard link": file_link(["/H"]),
    "symbolic link": file_link([]),
    "junction": folder_link,
    "volume mount point": mount_point,
}


def prepare(base: Path) -> tuple[Path, Path, Path]:
    for name in ("mount", "cache", "other"):
        (base / name).mkdir(parents=True)
    source, copy, other = base / "mount" / "file.bin", base / "cache" / "file.bin", base / "other"
    source.write_bytes(MOUNT)
    copy.write_bytes(COPY)
    (other / "file.bin").write_bytes(OTHER)
    return source, copy, other


def racing(connection: kernel_windows.Filter, base: Path, seconds: float = 30) -> dict[str, int]:
    """The copy's folder is swapped with a junction while it is being read."""
    source, copy, other = prepare(base)
    kernel_windows.offer(connection, str(source.parent), [(source.name, str(copy), len(COPY))])
    folder, kept = copy.parent, copy.parent.with_name("kept")
    stop = threading.Event()

    def swap() -> None:
        while not stop.is_set():
            try:
                folder.rename(kept)
                mklink("/J", str(folder), str(other))
                os.rmdir(folder)
                kept.rename(folder)
            except (OSError, subprocess.CalledProcessError):
                if not folder.exists() and kept.exists():
                    kept.rename(folder)

    worker = threading.Thread(target=swap)
    worker.start()
    seen: dict[str, int] = {}
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        got = read(source)
        seen[got] = seen.get(got, 0) + 1
    stop.set()
    worker.join()
    return seen


def another_user_can_write(folder: Path) -> bool:
    planted = folder / "planted"
    command = ("$p = ConvertTo-SecureString $env:AVFLTR_PASSWORD -AsPlainText -Force;"
               "$c = New-Object System.Management.Automation.PSCredential($env:AVFLTR_USER, $p);"
               "Start-Process cmd -Credential $c -Wait -WorkingDirectory $env:PUBLIC "
               f"-ArgumentList '/c echo x> \"{planted}\"'")
    subprocess.run(["powershell", "-NoProfile", "-Command", "$ErrorActionPreference = 'Stop';" + command], check=True)
    return planted.exists()


def main() -> int:
    subprocess.run(["fltmc", "load", "avfltr"], check=True)
    connection = kernel_windows.Filter.connect()
    assert connection is not None, "no port"
    top = Path(tempfile.mkdtemp())
    result: dict[str, object] = {}
    for number, (name, swap) in enumerate(CASES.items()):
        source, copy, other = prepare(top / str(number))
        kernel_windows.offer(connection, str(source.parent), [(source.name, str(copy), len(COPY))])
        assert read(source) == "copy", f"{name}: the redirection does not work before the swap"
        swap(copy, other)
        result[name] = read(source)
    result["swapped while reading"] = racing(connection, top / "race")
    private = top / "private"
    private.mkdir()
    make_private(private)  # the protection the driver's cache folder has
    result["another user can write into the cache folder"] = another_user_can_write(private)
    connection.close()
    subprocess.run(["fltmc", "unload", "avfltr"], check=True)
    print(json.dumps(result, indent=2))
    led_away = "OTHER" in (result[name] for name in CASES) or bool(result["swapped while reading"].get("OTHER"))  # type: ignore[attr-defined]
    return 1 if led_away or result["another user can write into the cache folder"] else 0


if __name__ == "__main__":
    sys.exit(main())
