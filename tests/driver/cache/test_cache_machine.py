"""The cache against a model: whatever order of storing, reading, pinning, evicting, damage, crash, rebuild and revoking,
only the right bytes are served to somebody allowed to have them, and nothing that is held is thrown away."""
from __future__ import annotations

import pytest
import hashlib
import os
import shutil
import tempfile
from pathlib import Path

from hypothesis import HealthCheck, settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, rule

from av_driver.cache.store import Cache
from av_driver.core import trace
from av_driver.errors import DriverError

pytestmark = pytest.mark.usefixtures("traced")

SCOPES = st.sampled_from(["ann", "bob"])
NUMBERS = st.integers(0, 5)
BUDGET = 9000


def blob(number: int) -> bytes:
    return bytes([number + 1]) * (900 + 400 * number)


def name(number: int) -> str:
    return hashlib.sha256(blob(number)).hexdigest()


class CacheMachine(RuleBasedStateMachine):
    @initialize()
    def start(self):
        self.base = Path(tempfile.mkdtemp(prefix="av-cache-machine-"))
        self.record, self.before = self.base / "trace", os.environ.get(trace.VARIABLE)
        os.environ[trace.VARIABLE] = str(self.record)  # every step is replayed against the proven rule at the end
        self.cache = self.new_cache()
        self.grants: set[tuple[str, str]] = set()
        self.pins: set[str] = set()
        self.leases: list = []
        self.damaged: set[str] = set()

    def new_cache(self) -> Cache:
        return Cache(self.base / "cache", budget_bytes=BUDGET, verify="always", free_bytes=lambda path: 1 << 40)

    def teardown(self):
        if hasattr(self, "cache"):
            for lease in self.leases:
                lease.close()
            self.cache.close()
            os.environ.pop(trace.VARIABLE)
            if self.before is not None:
                os.environ[trace.VARIABLE] = self.before
            wrong = trace.check(self.record.read_text(encoding="utf-8").splitlines()) if self.record.exists() else []
            shutil.rmtree(self.base, ignore_errors=True)
            assert not wrong, wrong

    def present(self) -> set[str]:
        return {path.parent.name + path.name for path in (self.base / "cache" / "objects").glob("*/*")}

    def held(self) -> set[str]:
        return self.pins | {lease.digest for lease in self.leases}

    def settle(self, before: set[str]) -> None:
        """What was dropped to make room takes its rights with it, and was not held."""
        gone = before - self.present()
        assert not gone & self.held()
        self.grants = {(scope, digest) for scope, digest in self.grants if digest not in gone}
        self.damaged -= gone

    @rule(number=NUMBERS, scope=SCOPES, wrong=st.booleans())
    def store(self, number, scope, wrong):
        source = self.base / "incoming"
        source.write_bytes(blob(number)[:-1] + b"\x00" if wrong else blob(number))
        before = self.present()
        already = name(number) in before
        try:
            self.cache.adopt(source, name(number), scope)
        except DriverError as error:
            assert (error.reason == "integrity_failed" and wrong) or error.reason == "disk_full"
        else:
            assert not wrong
            self.grants.add((scope, name(number)))
            assert already or name(number) not in self.damaged
        self.settle(before)

    @rule(number=NUMBERS, scope=SCOPES)
    def read(self, number, scope):
        digest = name(number)
        allowed = (scope, digest) in self.grants
        lease = self.cache.open(scope, digest)
        if not allowed or digest in self.damaged:
            assert lease is None
            if allowed:  # found damaged: put aside, with every right to it
                self.grants = {pair for pair in self.grants if pair[1] != digest}
                self.damaged.discard(digest)
        else:
            assert lease is not None and lease.path.read_bytes() == blob(number)
            self.leases.append(lease)

    @rule(position=NUMBERS)
    def done(self, position):
        if self.leases:
            self.leases.pop(position % len(self.leases)).close()

    @rule(number=NUMBERS)
    def pin(self, number):
        self.cache.pin("job", name(number))
        self.pins.add(name(number))

    @rule()
    def unpin(self):
        self.cache.unpin("job")
        self.pins.clear()

    @rule(size=st.integers(0, BUDGET))
    def evict(self, size):
        before = self.present()
        dropped = self.cache.evict(size)
        assert set(dropped) == before - self.present()
        assert self.cache.used() <= size or self.present() <= self.held()
        self.settle(before)

    @rule(number=NUMBERS)
    def damage(self, number):
        path = self.cache.path_of(name(number))
        if path.is_file() and not any(lease.digest == name(number) for lease in self.leases):
            path.chmod(0o600)
            path.write_bytes(b"x" + blob(number)[1:])
            self.damaged.add(name(number))

    @rule(scope=SCOPES)
    def revoke(self, scope):
        self.cache.revoke(scope)
        self.grants = {pair for pair in self.grants if pair[0] != scope}

    @rule()
    def crash(self):
        self.cache.close()
        self.leases.clear()
        self.cache = self.new_cache()

    @rule()
    def rebuild(self):
        assert self.cache.rebuild_index() == len(self.present())
        self.grants.clear()  # files give no rights back
        self.pins.clear()

    @invariant()
    def within_the_budget_and_in_step_with_the_disk(self):
        if hasattr(self, "cache"):
            assert self.cache.used() <= BUDGET
            assert self.cache.used() == sum(self.cache.path_of(d).stat().st_size for d in self.present())
            for scope, digest in self.grants:
                assert self.cache.may_read(scope, digest)


TestCacheMachine = CacheMachine.TestCase
TestCacheMachine.settings = settings(max_examples=60, stateful_step_count=30, deadline=None,
                                     suppress_health_check=[HealthCheck.too_slow])
