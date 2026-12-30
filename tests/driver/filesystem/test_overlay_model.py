"""The overlay against a plain folder: random operations must give the same listing and bytes, and a journal cut at any byte must
recover to the state after some whole number of operations."""
from __future__ import annotations

import uuid

import pytest
from hypothesis import HealthCheck, settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, rule

from av_driver.fs.overlay import Overlay
from av_driver.fs.tree import ROOT
from tests.driver.filesystem.test_overlay import env, names_of, read_all  # noqa: F401  (fixture)

pytestmark = pytest.mark.usefixtures("traced")

NAMES = ["a", "b", "c", "d"]
BASE = {"README.md": b"hello world\n", "models/a.bin": b"A" * 1500 + b"B" * 1000, "models/deep/b.txt": b"bee"}


class Model:
    """The plain folder: files and folders, nothing else."""

    def __init__(self):
        self.files = dict(BASE)
        self.dirs = {"", "models", "models/deep"}

    def children(self, path):
        pre = path + "/" if path else ""
        names = {p[len(pre):].split("/")[0] for p in list(self.files) + [d for d in self.dirs if d] if p.startswith(pre) and p != path}
        return sorted(names)


def ino_of(host, path):
    ino = ROOT
    for part in [p for p in path.split("/") if p]:
        ino = host.lookup(ino, part)
    return ino


class OverlayMachine(RuleBasedStateMachine):
    def __init__(self):
        super().__init__()
        make, snap, tmp = self.make_env
        self.host, self.model = Overlay(snap, self.service, tmp / f"ov-{uuid.uuid4().hex}"), Model()

    paths = st.lists(st.sampled_from(NAMES + ["models", "deep"]), min_size=1, max_size=3).map("/".join)

    def parent(self, path):
        head, _, name = path.rpartition("/")
        return head, name

    @rule(path=paths, data=st.binary(max_size=40))
    def create_and_write(self, path, data):
        head, name = self.parent(path)
        if head not in self.model.dirs or path in self.model.files or path in self.model.dirs:
            return
        handle = self.host.create(ino_of(self.host, head), name)
        self.host.write(handle, 0, data)
        self.host.release(handle)
        self.model.files[path] = data

    @rule(path=paths, data=st.binary(min_size=1, max_size=20), at=st.integers(0, 3000))
    def overwrite(self, path, data, at):
        if path not in self.model.files:
            return
        handle = self.host.open(ino_of(self.host, path), 0o2)
        self.host.write(handle, at, data)
        self.host.release(handle)
        old = self.model.files[path]
        old = old + b"\0" * max(0, at - len(old))
        self.model.files[path] = old[:at] + data + old[at + len(data):]

    @rule(path=paths, size=st.integers(0, 3000))
    def truncate(self, path, size):
        if path not in self.model.files:
            return
        self.host.truncate(ino_of(self.host, path), size)
        old = self.model.files[path]
        self.model.files[path] = old[:size] + b"\0" * max(0, size - len(old))

    @rule(path=paths)
    def delete(self, path):
        if path not in self.model.files:
            return
        head, name = self.parent(path)
        self.host.unlink(ino_of(self.host, head), name)
        del self.model.files[path]

    @rule(path=paths)
    def mkdir(self, path):
        head, name = self.parent(path)
        if head not in self.model.dirs or path in self.model.files or path in self.model.dirs:
            return
        self.host.mkdir(ino_of(self.host, head), name)
        self.model.dirs.add(path)

    @rule(path=paths)
    def rmdir(self, path):
        if path not in self.model.dirs or not path or self.model.children(path):
            return
        head, name = self.parent(path)
        self.host.rmdir(ino_of(self.host, head), name)
        self.model.dirs.discard(path)

    @rule(src=paths, dst=paths)
    def rename_file(self, src, dst):
        dh, dn = self.parent(dst)
        if src not in self.model.files or dh not in self.model.dirs or dst in self.model.dirs or src == dst:
            return
        sh, sn = self.parent(src)
        self.host.rename(ino_of(self.host, sh), sn, ino_of(self.host, dh), dn)
        self.model.files[dst] = self.model.files.pop(src)

    @rule(src=paths, dst=paths)
    def rename_dir(self, src, dst):
        dh, dn = self.parent(dst)
        if src not in self.model.dirs or not src or dh not in self.model.dirs or dst in self.model.files or dst in self.model.dirs:
            return
        if dst == src or dst.startswith(src + "/"):
            return
        sh, sn = self.parent(src)
        self.host.rename(ino_of(self.host, sh), sn, ino_of(self.host, dh), dn)
        pre = src + "/"
        self.model.files = {(dst + p[len(src):] if p.startswith(pre) else p): d for p, d in self.model.files.items()}
        self.model.dirs = {(dst + d[len(src):] if d == src or d.startswith(pre) else d) for d in self.model.dirs}

    @invariant()
    def same_as_a_plain_folder(self):
        for directory in self.model.dirs:
            assert names_of(self.host, ino_of(self.host, directory)) == self.model.children(directory), directory
        for path, data in self.model.files.items():
            assert read_all(self.host, path) == data, path
            assert self.host.getattr(ino_of(self.host, path)).size == len(data)


@pytest.mark.parametrize("copied", ["whole", "lazily"])
def test_random_operations_match_a_plain_folder(env, copied, monkeypatch):  # noqa: F811
    if copied == "lazily":
        from av_driver.fs import lazyfile

        monkeypatch.setattr(lazyfile, "LAZY_FROM", 1)
        monkeypatch.setattr(lazyfile, "BLOCK", 4)
    OverlayMachine.make_env = env
    OverlayMachine.service = env[0]().service
    machine = OverlayMachine.TestCase
    machine.settings = settings(max_examples=40, stateful_step_count=25, deadline=None, suppress_health_check=list(HealthCheck))
    machine("runTest").runTest()


def test_a_journal_cut_at_any_byte_recovers_to_whole_operations(env, tmp_path):  # noqa: F811
    make, snap, tmp = env
    host = make()
    states = [sorted(host.view) + sorted(host.dirs)]
    ops = [lambda h: h.create(ROOT, "n1"), lambda h: h.mkdir(ROOT, "d"), lambda h: h.unlink(h.lookup(ROOT, "models"), "a.bin"),
           lambda h: h.rename(ROOT, "README.md", h.lookup(ROOT, "d"), "r"), lambda h: h.chmod(h.lookup(ROOT, "n1"), 0o755)]
    for op in ops:
        result = op(host)
        if isinstance(result, int) and host._handles.get(result):
            host.release(result)
        states.append(sorted(host.view) + sorted(host.dirs))
    journal = (tmp / "ov" / "journal.log").read_bytes()
    seen = set()
    for cut in range(len(journal) + 1):
        (tmp / "ov" / "journal.log").write_bytes(journal[:cut])
        again = make()
        seen.add(tuple(sorted(again.view) + sorted(again.dirs)))
    wanted = {tuple(s) for s in states}
    assert seen <= wanted, "a cut journal recovered to a state that is not after a whole number of operations"
    assert len(seen) == len(wanted)
    (tmp / "ov" / "journal.log").write_bytes(journal)
    assert make().diff() == host.diff()
