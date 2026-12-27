"""Run INSIDE a disposable Windows test machine, as administrator, with test signing on and Driver Verifier enabled for
avfltr.sys (`verifier /standard /driver avfltr.sys`). Never on a working computer.

    python vm_test.py C:\\path\\to\\folder-with-avfltr.sys-and-inf

Needs the av_driver package importable and one further local user (name and password in AVFLTR_USER, AVFLTR_PASSWORD).
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

from av_driver import kernel_windows


def run(*command: str) -> None:
    subprocess.run(command, check=True)


def read(path: Path) -> bytes:
    return path.read_bytes()


def main(folder: str) -> int:
    run("pnputil", "/add-driver", str(Path(folder) / "avfltr.inf"), "/install")  # needs a signed avfltr.cat
    for _ in range(1000):
        run("fltmc", "load", "avfltr")
        run("fltmc", "unload", "avfltr")
    run("fltmc", "load", "avfltr")
    base = Path(tempfile.mkdtemp())
    # the other user must be able to read both files, or the check below proves nothing
    run("icacls", str(base), "/grant", "*S-1-5-32-545:(OI)(CI)RX")
    source, target = base / "source.bin", base / "target.bin"
    source.write_bytes(b"from the mount")
    target.write_bytes(b"from the copy")
    connection = kernel_windows.Filter.connect()
    assert connection is not None, "no port"
    assert kernel_windows.offer(connection, str(base), [("source.bin", str(target), 13)]) == 1
    assert read(source) == b"from the copy"
    with open(source, "r+b") as handle:  # an open for writing is not redirected
        assert handle.read() == b"from the mount"
    for bad in ("relative", "\\Device\\x\\..\\y", "\\Device\\x\\\\y"):
        try:
            connection.add(bad, "\\Device\\z")
            raise AssertionError(f"accepted {bad!r}")
        except Exception as error:  # noqa: BLE001
            assert "refused" in str(error), error
    other = subprocess.run(["powershell", "-NoProfile", "-Command",
                            "$ErrorActionPreference = 'Stop';"  # a program that did not start fails the step
                            "$p = ConvertTo-SecureString $env:AVFLTR_PASSWORD -AsPlainText -Force;"
                            "$c = New-Object System.Management.Automation.PSCredential($env:AVFLTR_USER, $p);"
                            f"Start-Process cmd -Credential $c -Wait -WorkingDirectory $env:PUBLIC -ArgumentList '/c type \"{source}\" > C:\\Users\\Public\\seen.txt'"],
                           check=False)
    assert other.returncode == 0 and read(Path(os.environ["PUBLIC"]) / "seen.txt") == b"from the mount", "another user was redirected"
    connection.close()
    assert read(source) == b"from the mount", "the redirection outlived its connection"
    run("fltmc", "unload", "avfltr")
    run("verifier", "/query")
    print("avfltr: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1]))
