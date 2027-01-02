"""`av merge` three-way/fast-forward/conflict paths and `av pull` against a scripted registry."""
import json

import pytest
from click.testing import CliRunner

from python.av_engine import client as client_mod
from python.av_engine import sync
from av_areas.vault.service import pulling
from python.av_cli.main import cli


def av(*args):
    return CliRunner().invoke(cli, list(args))


def data(result):
    assert result.exit_code == 0, result.output
    return json.loads(result.output)["data"]


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    monkeypatch.setattr(client_mod.VaultClient, "server_available", lambda self: False)
    assert av("init", "--mode", "local", "--yes", "--no-repl").exit_code == 0
    return tmp_path


def commit(repo, name, text, message):
    (repo / name).write_text(text)
    assert av("add", name).exit_code == 0
    return data(av("--output", "json", "commit", "-m", message, "--no-upload"))["hash"]


def diverge(repo, same_file=False):
    commit(repo, "base.txt", "b", "base")
    av("branch", "dev")
    av("checkout", "dev")
    dev = commit(repo, "a.txt" if same_file else "dev.txt", "dev", "dev work")
    av("checkout", "main")
    main = commit(repo, "a.txt" if same_file else "main.txt", "main", "main work")
    return main, dev


def test_merge_validation_errors(repo):
    assert av("merge", "dev").exit_code == 15
    commit(repo, "a.txt", "1", "first")
    assert av("merge", "ghost").exit_code == 15
    assert av("merge", "--ours", "--theirs", "main").exit_code == 15
    same = av("--output", "json", "merge", "main")
    assert json.loads(same.output)["data"]["reason"] == "up_to_date"
    assert "Already up to date" in av("merge", "main").output
    (repo / ".av" / "HEAD").write_text("a" * 40)
    assert av("merge", "main").exit_code == 15
    assert av("pull").exit_code == 15


def test_merge_fast_forward_and_up_to_date(repo):
    first = commit(repo, "a.txt", "1", "first")
    av("branch", "dev")
    av("checkout", "dev")
    second = commit(repo, "b.txt", "2", "second")
    av("checkout", "main")
    assert (repo / "b.txt").exists() is False
    out = av("merge", "dev")
    assert out.exit_code == 0 and "Fast-forwarded main" in out.output and (repo / "b.txt").exists()
    assert data(av("--output", "json", "merge", "dev"))["reason"] == "up_to_date"
    av("checkout", "dev")
    assert data(av("--output", "json", "merge", "main"))["reason"] == "up_to_date"
    av("reset", "--hard", "--yes", first)
    ff = data(av("--output", "json", "merge", second))
    assert ff["fast_forward"] is True and ff["to"] == second


def test_merge_three_way_clean(repo):
    main, dev = diverge(repo)
    merged = data(av("--output", "json", "merge", "dev", "-m", "join"))
    assert merged["merged"] is True
    assert (repo / "dev.txt").exists() and (repo / "main.txt").exists()
    head = data(av("--output", "json", "show"))
    assert head["message"] == "join" and len(head["parents"]) == 2


def test_merge_conflict_report_and_policies(repo):
    main, dev = diverge(repo, same_file=True)
    report = repo / "report.json"
    conflict = av("merge", "dev", "--conflict-report", str(report))
    assert conflict.exit_code == 14 and "Merge conflicts in 1 file" in conflict.output
    assert json.loads(report.read_text())["conflict_count"] == 1
    assert (repo / ".av" / "last_conflict.json").exists()
    as_json = av("--output", "json", "merge", "dev")
    assert json.loads(as_json.output)["error"]["code"] == "merge_conflict"
    assert av("merge", "dev", "--theirs").exit_code == 0 and (repo / "a.txt").read_text() == "dev"


def test_merge_dirty_tree_blocks(repo):
    diverge(repo, same_file=True)
    (repo / "a.txt").write_text("dirty")
    dirty = av("merge", "dev")
    assert dirty.exit_code == 15 and "uncommitted changes" in dirty.output
    assert av("--output", "json", "merge", "dev").exit_code == 15


def test_merge_ours_keeps_local(repo):
    diverge(repo, same_file=True)
    assert av("merge", "dev", "--ours").exit_code == 0
    assert (repo / "a.txt").read_text() == "main"


def test_merge_respects_policy_and_force(repo):
    diverge(repo)
    av("policy", "set", "main", "--require-signature")
    assert av("merge", "dev").exit_code == 16
    assert av("merge", "dev", "--force").exit_code == 0


class Registry:
    """Scripted stand-in for VaultClient used by pull."""

    def __init__(self, tip=None, rows=None, up=True):
        self.tip, self.rows, self.up = tip, rows or [], up
        self.asked = []

    def server_available(self):
        return self.up

    def get_ref(self, name):
        return self.tip

    def list_commits(self, project, limit, offset, include_layers):
        self.asked.append(offset)
        if self.rows is None:
            return {"commits": []}
        page = self.rows.get(offset, []) if isinstance(self.rows, dict) else self.rows
        nxt = max(self.rows) if isinstance(self.rows, dict) and offset == 0 and len(self.rows) > 1 else None
        return {"commits": page, "next_offset": nxt}


def row(h, parent=None, tree=None):
    return {"hash": h * 64, "parent_hash": parent * 64 if parent else None, "tree": tree or {}, "message": h,
            "author": "x", "project_id": "p"}


@pytest.fixture
def pull_env(repo, monkeypatch):
    monkeypatch.setattr(sync, "receive_tags", lambda root, client, cfg: [])
    monkeypatch.setattr(sync, "ensure_objects_local", lambda root, client, tree: None)
    monkeypatch.setattr(pulling, "_materialize_tree", lambda root, client, tree, idx, **_: None)

    def use(reg):
        monkeypatch.setattr(client_mod, "VaultClient", lambda *a, **k: reg)
        return reg

    return repo, use


def test_pull_states(pull_env):
    repo, use = pull_env
    use(Registry(up=False))
    assert av("pull").exit_code == 15
    use(Registry(tip=None))
    assert "nothing to pull" in av("pull").output
    assert data(av("--output", "json", "pull"))["reason"] == "no_remote_branch"
    local = commit(repo, "a.txt", "1", "first")
    use(Registry(tip=local))
    assert "Already up to date" in av("pull").output
    assert data(av("--output", "json", "pull"))["reason"] == "up_to_date"


def test_pull_fast_forwards_and_pages(pull_env):
    repo, use = pull_env
    local = commit(repo, "a.txt", "1", "first")
    c, d = "c", "d"
    reg = use(Registry(tip=d * 64, rows={0: [row(d, c)], 500: [row(c, local[0])]}))
    reg.rows[500][0]["parent_hash"] = local
    out = av("pull")
    assert out.exit_code == 0 and "Fast-forwarded main" in out.output and "2 new commit(s)" in out.output
    assert reg.asked == [0, 500]
    assert (repo / ".av" / "refs" / "heads" / "main").read_text().strip() == d * 64


def test_pull_json_force_and_dirty(pull_env):
    repo, use = pull_env
    local = commit(repo, "a.txt", "1", "first")
    new = row("e", None)
    new["parent_hash"] = local
    use(Registry(tip="e" * 64, rows=[new]))
    (repo / "a.txt").write_text("dirty")
    blocked = av("pull")
    assert blocked.exit_code == 15 and "uncommitted changes" in blocked.output
    assert av("--output", "json", "pull").exit_code == 15
    # the blocked attempts above already stored the fetched commit locally
    done = data(av("--output", "json", "pull", "--force"))
    assert done["pulled"] is True and done["new_commits"] == 0 and done["from"] == local


def test_pull_diverged_and_broken(pull_env):
    repo, use = pull_env
    commit(repo, "a.txt", "1", "first")
    use(Registry(tip="f" * 64, rows=[row("f")]))
    diverged = av("pull")
    assert diverged.exit_code == 14 and "have diverged" in diverged.output and "av merge fffffff" in diverged.output
    as_json = av("--output", "json", "pull")
    assert json.loads(as_json.output)["error"]["data"]["reason"] == "diverged"
    use(Registry(tip="9" * 64, rows=[]))
    broken = av("pull")
    assert broken.exit_code == 15 and "Remote history is broken" in broken.output
    empty = repo / ".av" / "refs" / "heads" / "main"
    empty.unlink()
    use(Registry(tip="f" * 64, rows=[row("f")]))
    assert av("pull").exit_code == 0
