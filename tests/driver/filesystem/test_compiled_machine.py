"""Random changes to a writable folder: after every one the compiled callbacks answer what the Python callbacks answer, for every
path that exists or existed."""
from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest
from hypothesis import HealthCheck, settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, rule, run_state_machine_as_test

from av_driver.cache.memory import MemoryCache
from av_driver.cache.service import ObjectService
from av_driver.cache.store import Cache
from av_driver.errors import DriverError
from av_driver.fs.tree import ROOT
from av_driver.io.engine import Engine
from tests.driver.filesystem.test_compiled_dokany import FOLDER_PATHS, Folder, ino_of
from tests.driver.filesystem.test_host import entry
from tests.driver.io.faultsource import FaultySource

pytest.importorskip("av_driver._core", reason="the compiled core was not built here")
pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Dokany exists on Windows only; the path walk is shared")

NAMES = st.sampled_from(["a.bin", "b.txt", "models", "deep", "README.md", "readme.MD", "empty", "new", "ünï"])
WHICH = st.integers(0, 2**16)


@pytest.fixture(autouse=True)
def compiled_core_chosen(monkeypatch):
    monkeypatch.delenv("AV_DRIVER_CORE", raising=False)


def test_both_callback_sets_answer_alike_after_any_changes(tmp_path_factory):
    class Machine(RuleBasedStateMachine):
        @initialize()
        def mount(self):
            root = tmp_path_factory.mktemp("folder")
            source = FaultySource()
            files = {name: entry(name, source, content) for name, content in
                     (("README.md", b"hello\n"), ("models/a.bin", b"A" * 700), ("models/deep/b.txt", b"bee"), ("empty", b""))}
            cache = Cache(root / "cache", budget_bytes=1_000_000)
            engine = Engine(source, cache.partial_dir(), sleep=lambda s: None)
            service = ObjectService(cache, engine, "local:test", MemoryCache(1 << 20))
            self.parts = SimpleNamespace(engine=engine, cache=cache)
            self.folder = Folder(service, files, root / "overlay")
            self.host = self.folder.host
            self.seen = set(FOLDER_PATHS)

        def paths(self):
            """Every path of the folder as it is now, as (path, is a folder)."""
            found, todo = [("", True)], [(ROOT, "")]
            while todo:
                ino, at = todo.pop()
                for item in self.host.readdir(ino):
                    name, child, kind = item[0], item[1], item[2]
                    if name in (".", "..", ".av-provenance"):
                        continue
                    path = f"{at}\\{name}"
                    found.append((path, kind == "dir"))
                    if kind == "dir":
                        todo.append((child, path))
            return sorted(found)

        def pick(self, which, folders):
            choices = [path for path, is_folder in self.paths() if is_folder == folders]
            return choices[which % len(choices)] if choices else None

        def split(self, path):
            parent, _, name = path.rpartition("\\")
            return ino_of(self.host, parent), name

        def change(self, act):
            try:
                act()
            except DriverError:
                pass  # a refusal (a name that exists, a folder that is not empty) changes nothing

        @rule(which=WHICH, name=NAMES)
        def make_file(self, which, name):
            parent = self.pick(which, True)
            self.change(lambda: self.host.release(self.host.create(ino_of(self.host, parent), name)))

        @rule(which=WHICH, name=NAMES)
        def make_folder(self, which, name):
            parent = self.pick(which, True)
            self.change(lambda: self.host.mkdir(ino_of(self.host, parent), name))

        @rule(which=WHICH, data=st.binary(max_size=40), offset=st.integers(0, 900))
        def write(self, which, data, offset):
            path = self.pick(which, False)
            if path is None:
                return

            def act():
                handle = self.host.open(ino_of(self.host, path), 0o2)
                try:
                    self.host.write(handle, offset, data)
                finally:
                    self.host.release(handle)

            self.change(act)

        @rule(which=WHICH, size=st.integers(0, 900))
        def truncate(self, which, size):
            path = self.pick(which, False)
            if path is not None:
                self.change(lambda: self.host.truncate(ino_of(self.host, path), size))

        @rule(which=WHICH, mode=st.sampled_from([0o600, 0o644, 0o755]))
        def chmod(self, which, mode):
            path = self.pick(which, False)
            if path is not None:
                self.change(lambda: self.host.chmod(ino_of(self.host, path), mode))

        @rule(which=WHICH, folders=st.booleans())
        def delete(self, which, folders):
            path = self.pick(which, folders)
            if path:
                parent, name = self.split(path)
                self.change(lambda: (self.host.rmdir if folders else self.host.unlink)(parent, name))

        @rule(which=WHICH, folders=st.booleans(), into=WHICH, name=NAMES)
        def rename(self, which, folders, into, name):
            path, target = self.pick(which, folders), self.pick(into, True)
            if path and target is not None:
                parent, old = self.split(path)
                self.change(lambda: self.host.rename(parent, old, ino_of(self.host, target), name))

        @rule()
        def save(self):
            self.change(lambda: self.host.save_point("step"))

        @rule(which=WHICH)
        def go_back(self, which):
            points = self.host.points()
            if points:
                self.change(lambda: self.host.restore_point(points[which % len(points)]["id"], self.host.snapshot))

        @rule()
        def discard(self):
            self.change(self.host.discard)

        @invariant()
        def the_two_answer_alike(self):
            now = {path or "\\" for path, _ in self.paths()}
            self.seen |= now
            self.folder.check(sorted(self.seen), "after a change")

        def teardown(self):
            if hasattr(self, "folder"):
                self.folder.close()
                self.parts.engine.close()
                self.parts.cache.close()

    run_state_machine_as_test(Machine, settings=settings(
        max_examples=40, stateful_step_count=15, deadline=None, suppress_health_check=[HealthCheck.too_slow]))
