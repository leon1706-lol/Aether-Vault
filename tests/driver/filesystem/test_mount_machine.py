"""Several mounts against a model: whatever happens to the branch and to other mounts, each mount shows the commit it was
pinned to, until it is refreshed or taken down."""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from click.testing import CliRunner
from hypothesis import HealthCheck, settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, precondition, rule, run_state_machine_as_test

from av_cli.main import cli
from av_driver.errors import DriverError
from av_driver.fs.manager import MountManager
from av_sdk import storage
from tests.driver.filesystem.test_manager import FakeAdapter

pytestmark = pytest.mark.usefixtures("traced")

NAMES = st.sampled_from(["m1", "m2", "m3"])
CONTENTS = [f"version {n}\n".encode() * (n + 1) for n in range(3)]


def test_every_mount_keeps_its_commit(repo, tmp_path_factory, monkeypatch):
    monkeypatch.setenv("AV_DRIVER_HOME", str(tmp_path_factory.mktemp("avhome") / "driver"))
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    commits = []
    for content in CONTENTS:
        (repo / "a.txt").write_bytes(content)
        for args in (["add", "a.txt"], ["commit", "-m", "next", "--no-upload"]):
            assert CliRunner().invoke(cli, args).exit_code == 0
        commits.append(storage.open_repository(repo).resolve("main").commit)
    head = Path(repo) / ".av" / "refs" / "heads" / "main"

    class MountMachine(RuleBasedStateMachine):
        @initialize()
        def start(self):
            self.points = tmp_path_factory.mktemp("points")
            self.adapter = FakeAdapter()
            self.manager = MountManager(self.adapter, wait=5)
            self.model: dict[str, int] = {}  # mount name -> version
            self.open: dict[str, tuple] = {}
            self.move(2)

        def teardown(self):
            if hasattr(self, "manager"):
                self.manager.unmount_all()
                shutil.rmtree(self.points, ignore_errors=True)

        def host(self, name):
            record = next(r for r in self.manager.listing() if r["name"] == name)
            return self.adapter.hosts[record["path"]]

        @rule(version=st.integers(0, 2))
        def move(self, version):
            head.write_text(commits[version], encoding="ascii")
            self.tip = version

        @rule(name=NAMES)
        def mount(self, name):
            point = self.points / name
            point.mkdir(exist_ok=True)
            spec = {"path": str(point), "repo": {"kind": "local", "root": str(repo)}, "name": name}
            if name in self.model:
                with pytest.raises(DriverError):
                    self.manager.mount(spec)
            else:
                assert self.manager.mount(spec)["commit"] == commits[self.tip]
                self.model[name] = self.tip

        @precondition(lambda self: self.model)
        @rule(data=st.data())
        def hold(self, data):
            name = data.draw(st.sampled_from(sorted(self.model)))
            if name not in self.open:
                host = self.host(name)
                self.open[name] = (host, host.open(host.lookup(1, "a.txt")))

        @precondition(lambda self: self.open)
        @rule(data=st.data())
        def let_go(self, data):
            name = data.draw(st.sampled_from(sorted(self.open)))
            host, handle = self.open.pop(name)
            host.release(handle)

        @precondition(lambda self: self.model)
        @rule(data=st.data())
        def refresh(self, data):
            name = data.draw(st.sampled_from(sorted(self.model)))
            if name in self.open:  # refused while a program has files open, whether or not the branch moved
                with pytest.raises(DriverError):
                    self.manager.refresh(name)
            else:
                self.manager.refresh(name)
                self.model[name] = self.tip

        @precondition(lambda self: self.model)
        @rule(data=st.data())
        def unmount(self, data):
            name = data.draw(st.sampled_from(sorted(self.model)))
            if name in self.open:
                host, handle = self.open.pop(name)
                host.release(handle)
            self.manager.unmount(name)
            del self.model[name]

        @invariant()
        def each_mount_shows_its_own_commit(self):
            if not hasattr(self, "manager"):
                return
            assert sorted(r["name"] for r in self.manager.listing()) == sorted(self.model)
            for name, version in self.model.items():
                host = self.host(name)
                handle = host.open(host.lookup(1, "a.txt"))
                assert host.read(handle, 0, 10_000) == CONTENTS[version]
                host.release(handle)

    run_state_machine_as_test(MountMachine, settings=settings(max_examples=15, stateful_step_count=20, deadline=None,
                                                              suppress_health_check=[HealthCheck.too_slow]))
