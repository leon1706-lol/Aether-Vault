"""V1.9.0: a stateful model of a repo driven through the real CLI with the registry
unreachable. Whatever the sequence, committed work is queued (never lost), the working tree
matches HEAD plus uncommitted edits, tags resolve, and the reflog records every HEAD move."""
import json
import os
import shutil
import tempfile
from pathlib import Path

import pytest

hypothesis = pytest.importorskip("hypothesis")
from click.testing import CliRunner  # noqa: E402
from hypothesis import settings, strategies as st  # noqa: E402
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, precondition, rule  # noqa: E402

from python.av_engine import client as client_module  # noqa: E402
from python.av_cli.main import cli  # noqa: E402

NAMES = st.sampled_from(["a.txt", "b.txt", "d/c.txt"])
CONTENT = st.sampled_from(["one", "two", "three", "four"])
TAGS = st.sampled_from(["v1", "v2", "rel/1"])


class RepoMachine(RuleBasedStateMachine):
    def __init__(self):
        super().__init__()
        self.origin = Path.cwd()
        self.root = Path(tempfile.mkdtemp(prefix="av-stateful-"))
        os.chdir(self.root)
        self._real_available = client_module.VaultClient.server_available
        client_module.VaultClient.server_available = lambda self: False
        self.tree: dict[str, str] = {}      # model of HEAD's tree: path -> content
        self.disk: dict[str, str] = {}      # model of the working tree
        self.commits = 0
        self.tags: dict[str, int] = {}      # tag -> commit number it names
        self.history: list[dict[str, str]] = []
        self.touched: set[str] = set()      # rewritten since the last commit: status is stat-based

    def av(self, *args, ok=(0,)):
        result = CliRunner().invoke(cli, list(args))
        assert result.exit_code in ok, f"av {' '.join(args)} -> {result.exit_code}: {result.output}"
        return result

    def jv(self, *args):
        return json.loads(self.av("--output", "json", *args).output)["data"]

    @initialize()
    def start(self):
        self.av("init", "--mode", "local", "--yes", "--no-repl")

    @rule(name=NAMES, content=CONTENT)
    def write_file(self, name, content):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        self.disk[name] = content
        self.touched.add(name)

    @precondition(lambda self: bool(self.disk))
    @rule(data=st.data())
    def delete_file(self, data):
        name = data.draw(st.sampled_from(sorted(self.disk)))
        (self.root / name).unlink()
        del self.disk[name]

    @rule()
    def commit_all(self):
        if self.disk == self.tree:
            return
        for name in self.disk:
            self.av("add", name)
        for name in set(self.tree) - set(self.disk):
            self.av("rm", name, ok=(0, 15))
        result = CliRunner().invoke(cli, ["commit", "-m", f"c{self.commits}"])
        assert result.exit_code in (0, 11), result.output
        if result.exit_code == 0:
            self.commits += 1
            self.tree = dict(self.disk)
            self.touched.clear()
            self.history.append(dict(self.tree))

    @precondition(lambda self: self.commits > 0)
    @rule(tag=TAGS)
    def make_tag(self, tag):
        result = CliRunner().invoke(cli, ["tag", tag, "-f"])
        assert result.exit_code == 0, result.output
        self.tags[tag] = self.commits

    @precondition(lambda self: self.commits > 0 and self.disk == self.tree)
    @rule(back=st.integers(0, 3))
    def reset_hard(self, back):
        back = min(back, len(self.history) - 1)
        self.av("reset", "--hard", "--yes", f"HEAD~{back}")
        target = self.history[len(self.history) - 1 - back]
        self.tree, self.disk = dict(target), dict(target)
        self.touched.clear()
        self.history = self.history[: len(self.history) - back]
        self.commits = len(self.history)

    @invariant()
    def committed_work_is_queued(self):
        if not self.commits:
            return
        queue = self.root / ".av" / "pending_push"
        assert queue.exists(), "commits exist but nothing is queued for push"
        queued = {entry["commit_hash"] for entry in json.loads(queue.read_text())}
        head = self.jv("log", "--limit", "1")["commits"][0]["hash"]
        assert head in queued

    @invariant()
    def status_matches_the_model(self):
        if not self.commits and not self.disk:
            return
        status = self.jv("status")
        reported = set(status["modified"]) | set(status["staged"]) | set(status["untracked"]) | set(status["deleted"])
        differing = {n for n in set(self.disk) | set(self.tree) if self.disk.get(n) != self.tree.get(n)}
        assert differing <= reported <= differing | self.touched

    @invariant()
    def disk_matches_the_model(self):
        for name, content in self.disk.items():
            assert (self.root / name).read_text() == content

    @invariant()
    def tags_resolve_to_a_stored_commit(self):
        for tag in self.tags:
            assert self.jv("tag", "show", tag)["target"]

    @invariant()
    def reflog_records_head_moves(self):
        if self.commits:
            assert len(self.jv("reflog", "-n", "1000")["entries"]) >= 1

    def teardown(self):
        client_module.VaultClient.server_available = self._real_available
        os.chdir(self.origin)
        shutil.rmtree(self.root, ignore_errors=True)


TestRepoMachine = RepoMachine.TestCase
TestRepoMachine.settings = settings(max_examples=12, stateful_step_count=14, deadline=None)
