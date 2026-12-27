"""Run INSIDE the disposable Windows test machine, after vm_test.py passed, as administrator with Driver Verifier on.

    python vm_soak.py HOURS

Readers keep opening the files of a stand-in mount while the filter is offered copies, cleared, disconnected, killed with
its client and unloaded. A read may return the file or its own copy, never anything else.
"""
from __future__ import annotations

import random
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from av_driver import kernel_windows

FILES = 500
READERS = 8


def source_bytes(index: int) -> bytes:
    return b"mount %05d" % index


def copy_bytes(index: int) -> bytes:
    return b"copy %05d" % index


def prepare(base: Path) -> list[tuple[str, str, int]]:
    (base / "mount").mkdir(exist_ok=True)
    (base / "copies").mkdir(exist_ok=True)
    copies = []
    for index in range(FILES):
        (base / "mount" / f"{index}.bin").write_bytes(source_bytes(index))
        target = base / "copies" / f"{index}.bin"
        target.write_bytes(copy_bytes(index))
        copies.append((f"{index}.bin", str(target), len(copy_bytes(index))))
    return copies


def connect() -> kernel_windows.Filter:
    connection = kernel_windows.Filter.connect()
    assert connection is not None, "no port"
    return connection


def holder(base: Path) -> int:
    """A runtime that registers its copies and then waits to be killed."""
    connection = connect()
    kernel_windows.offer(connection, str(base / "mount"), prepare_list(base))
    print("offered", flush=True)
    time.sleep(3600)
    return 0


def prepare_list(base: Path) -> list[tuple[str, str, int]]:
    return [(f"{i}.bin", str(base / "copies" / f"{i}.bin"), len(copy_bytes(i))) for i in range(FILES)]


def main(hours: float) -> int:
    base = Path(tempfile.mkdtemp())
    copies = prepare(base)
    mount = base / "mount"
    stop = threading.Event()
    reads = [0, 0]  # from the mount, from the copy
    wrong: list[str] = []

    def reader() -> None:
        while not stop.is_set():
            index = random.randrange(FILES)
            data = (mount / f"{index}.bin").read_bytes()
            if data == source_bytes(index):
                reads[0] += 1
            elif data == copy_bytes(index):
                reads[1] += 1
            else:
                wrong.append(f"{index}: {data!r}")
                stop.set()

    def expect(content) -> None:
        for index in random.sample(range(FILES), 50):
            found = (mount / f"{index}.bin").read_bytes()
            assert found == content(index), f"{index}: {found!r}"

    def fltmc(verb: str) -> None:
        subprocess.run(["fltmc", verb, "avfltr"], check=True, capture_output=True)

    subprocess.run(["fltmc", "load", "avfltr"], check=False, capture_output=True)
    threads = [threading.Thread(target=reader, daemon=True) for _ in range(READERS)]
    for thread in threads:
        thread.start()
    end, last, cycles, kills, unloads = time.monotonic() + hours * 3600, time.monotonic(), 0, 0, 0
    while time.monotonic() < end and not stop.is_set():
        cycles += 1
        connection = connect()
        assert kernel_windows.offer(connection, str(mount), copies) == FILES
        expect(copy_bytes)
        assert kernel_windows.offer(connection, str(mount), copies[:100]) == 100  # replacing entries
        if cycles % 3 == 0:
            connection.send(kernel_windows.message(kernel_windows.CLEAR))
            expect(source_bytes)
        if cycles % 10 == 0:  # unload while the client is still connected
            fltmc("unload")
            expect(source_bytes)
            fltmc("load")
            unloads += 1
        connection.close()
        expect(source_bytes)
        if cycles % 7 == 0:  # the runtime is killed, its copies must be forgotten
            child = subprocess.Popen([sys.executable, __file__, "--holder", str(base)], stdout=subprocess.PIPE, text=True)
            assert child.stdout is not None and child.stdout.readline().strip() == "offered"
            expect(copy_bytes)
            child.kill()
            child.wait()
            time.sleep(0.2)
            expect(source_bytes)
            kills += 1
        if time.monotonic() - last > 300 or cycles == 1:
            last = time.monotonic()
            print(f"cycles {cycles} kills {kills} unloads {unloads} reads {reads[0]} mount, {reads[1]} copy", flush=True)
    stop.set()
    for thread in threads:
        thread.join(30)
    subprocess.run(["fltmc", "unload", "avfltr"], check=False, capture_output=True)
    print(f"cycles {cycles} kills {kills} unloads {unloads} reads {reads[0]} mount, {reads[1]} copy", flush=True)
    if wrong:
        print("WRONG BYTES:", wrong[:5])
        return 1
    print("avfltr soak: PASS")
    return 0


if __name__ == "__main__":
    if sys.argv[1] == "--holder":
        raise SystemExit(holder(Path(sys.argv[2])))
    raise SystemExit(main(float(sys.argv[1])))
