"""The transfer engine against a model, one transfer at a time under the test's control: the limits hold, a free worker
takes the most urgent waiting piece, and every reader ends with the right bytes, an error or its own cancellation."""
from __future__ import annotations

import pytest
import shutil
import tempfile
import time
from concurrent.futures import CancelledError
from pathlib import Path

from hypothesis import HealthCheck, settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, precondition, rule

from av_driver.io.engine import Engine
from av_driver.rules import admission
from tests.driver.io.faultsource import FaultySource

pytestmark = pytest.mark.usefixtures("traced")

CLASSES = st.sampled_from([admission.FOREGROUND, admission.WARM, admission.READAHEAD, admission.BACKGROUND])
BLOBS = [bytes([k + 1]) * (1200 + 300 * k) for k in range(6)]


def until(condition) -> None:
    deadline = time.monotonic() + 10
    while not condition():
        assert time.monotonic() < deadline, "the engine did not get there"
        time.sleep(0.002)


class SchedulerMachine(RuleBasedStateMachine):
    @initialize(workers=st.integers(1, 3))
    def start(self, workers):
        self.base = Path(tempfile.mkdtemp(prefix="av-scheduler-machine-"))
        self.source = FaultySource(block=400)
        self.digests = [self.source.add(blob) for blob in BLOBS]
        for digest in self.digests:
            self.source.hold(digest)
        self.workers = workers
        self.engine = Engine(self.source, self.base, workers=workers, inflight_bytes=1 << 20, sleep=lambda seconds: None)
        self.readers: list[tuple[int, object, bool]] = []  # (piece, future, cancelled by us)
        self.wanted: dict[int, int] = {}  # piece -> most urgent class, while nobody has let it through

    def teardown(self):
        if hasattr(self, "engine"):
            for gate in self.source.gate.values():
                gate.set()
            self.engine.drain(20)
            self.engine.close()
            shutil.rmtree(self.base, ignore_errors=True)

    def running(self) -> set[int]:
        return {n for n, digest in enumerate(self.digests) if self.source.entered[digest].is_set() and n in self.wanted}

    def settled(self) -> None:
        """Every free worker has taken a piece and reached its gate."""
        until(lambda: len(self.running()) == min(self.workers, len(self.wanted)))

    @rule(piece=st.integers(0, 5), cls=CLASSES)
    def ask(self, piece, cls):
        if piece not in self.wanted and self.source.gate[self.digests[piece]].is_set():
            return  # fetched and kept already
        self.readers.append((piece, self.engine.submit(self.digests[piece], len(BLOBS[piece]), cls), False))
        self.wanted[piece] = min(cls, self.wanted.get(piece, cls))
        self.settled()

    @precondition(lambda self: self.running())
    @rule(pick=st.integers(0, 5))
    def finish(self, pick):
        running = self.running()
        piece = sorted(running)[pick % len(running)]
        waiting = {n: cls for n, cls in self.wanted.items() if n not in running}
        self.source.gate[self.digests[piece]].set()
        del self.wanted[piece]
        for number, future, cancelled in self.readers:
            if number == piece and not cancelled:
                assert future.result(10).read_bytes() == BLOBS[piece]
        self.settled()
        if waiting:  # the free worker took one of the most urgent
            taken = self.running() - (running - {piece})
            assert {waiting[n] for n in taken} == {min(waiting.values())}, (waiting, taken)

    @precondition(lambda self: self.readers)
    @rule(pick=st.integers(0, 30))
    def give_up(self, pick):
        index = pick % len(self.readers)
        piece, future, cancelled = self.readers[index]
        if cancelled or future.done():
            return
        self.engine.cancel(future)
        self.readers[index] = (piece, future, True)
        assert future.done()
        if all(gone for number, _future, gone in self.readers if number == piece):
            self.wanted.pop(piece, None)
            until(lambda: self.engine.snapshot()["running"] <= len(self.wanted))
            self.source.entered[self.digests[piece]].clear()
            self.readers = [reader for reader in self.readers if reader[0] != piece]
        self.settled()

    @precondition(lambda self: self.wanted)
    @rule(pick=st.integers(0, 5), cls=CLASSES)
    def promote(self, pick, cls):
        piece = sorted(self.wanted)[pick % len(self.wanted)]
        self.engine.promote(self.digests[piece], cls)
        self.wanted[piece] = min(cls, self.wanted[piece])

    @invariant()
    def the_limits_hold(self):
        if not hasattr(self, "engine"):
            return
        snapshot = self.engine.snapshot()
        assert snapshot["running"] <= self.workers and self.source.max_active <= self.workers
        for _piece, future, cancelled in self.readers:
            if cancelled:
                assert future.done()
                try:
                    future.result(0)
                    raise AssertionError("a cancelled reader got data")
                except CancelledError:
                    pass


TestSchedulerMachine = SchedulerMachine.TestCase
TestSchedulerMachine.settings = settings(max_examples=30, stateful_step_count=25, deadline=None,
                                         suppress_health_check=[HealthCheck.too_slow])
