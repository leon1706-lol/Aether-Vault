"""Runs a short program that ends without warning at a named point, then runs it again to finish the work."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from av_driver.core import faults, trace

ROOT = Path(__file__).resolve().parents[2]


class Killed:
    """`run(verb, fault)` starts the program; every run appends to one trace, which `checked()` replays."""

    def __init__(self, program: str, work: Path, *args: object) -> None:
        self.program, self.args, self.record = program, [str(a) for a in args], work / "trace"
        self.env = {"AV_NO_DAEMON": "1", trace.VARIABLE: str(self.record),
                    "PYTHONPATH": os.pathsep.join([str(ROOT), os.environ.get("PYTHONPATH", "")])}

    def run(self, verb: str, fault: str = "") -> subprocess.CompletedProcess[str]:
        env = {**os.environ, **self.env, faults.VARIABLE: fault}
        return subprocess.run([sys.executable, "-c", self.program, *self.args, verb], env=env, capture_output=True,
                              text=True, timeout=180)

    def kill_then_finish(self, fault: str, first: str = "write", then: str = "finish") -> tuple[str, str]:
        """(what the killed run had said, what the finishing run said)."""
        killed = self.run(first, fault)
        assert killed.returncode == 77, f"{fault}: not reached\n{killed.stdout}{killed.stderr}"
        finished = self.run(then)
        assert finished.returncode == 0 and "done" in finished.stdout, f"{fault}\n{finished.stdout}{finished.stderr}"
        return killed.stdout, finished.stdout

    def checked(self) -> list[str]:
        return trace.check(self.record.read_text(encoding="utf-8").splitlines()) if self.record.is_file() else []
