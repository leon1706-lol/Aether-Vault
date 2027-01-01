"""av_engine.sync helpers: project resolution errors, paging, tree walking, ancestry, history queueing and tag reception."""
import json

import pytest
from click.testing import CliRunner

from python.av_engine import sync
from python.av_engine.exceptions import ValidationError
from python.av_cli.main import cli


class Reg:
    server_url = "http://reg"

    def __init__(self, projects=(), pages=(), found=(), available=True):
        self._projects, self._pages, self._found = list(projects), list(pages), set(found)
        self.available = available
        self.calls = 0

    def list_projects(self):
        return self._projects

    def list_commits(self, project_id, limit=0, offset=0, include_layers=True):
        self.calls += 1
        return self._pages.pop(0) if self._pages else None

    def batch_check_objects(self, hashes):
        return [h for h in hashes if h in self._found]

    def download_object(self, h, dest):
        return False


def project(name, pid):
    return {"project_name": name, "project_id": pid}


def test_resolve_project_errors_and_unique_prefix():
    with pytest.raises(ValidationError, match="No projects found"):
        sync.resolve_project(Reg(), "x")
    reg = Reg([project("alpha", "a" * 36), project("beta", "b" * 36)])
    assert sync.resolve_project(reg, "alp")["project_id"] == "a" * 36
    assert sync.resolve_project(reg, "b" * 36)["project_name"] == "beta"
    with pytest.raises(ValidationError, match="No project 'zzz'"):
        sync.resolve_project(reg, "zzz")
    many = Reg([project(f"p{i}", f"{i:036d}") for i in range(12)])
    with pytest.raises(ValidationError, match="(?s)ambiguous.*and 2 more"):
        sync.resolve_project(many, "p")


def test_iter_project_commits_stops_on_an_empty_page():
    row = {"hash": "h" * 64, "message": "m", "timestamp": 1, "parent_hash": None, "tree": {}}
    reg = Reg(pages=[{"commits": [row], "next_offset": 1}, None])
    commits = list(sync.iter_project_commits(reg, "p"))
    assert len(commits) == 1 and reg.calls == 2
    assert list(sync.iter_project_commits(Reg(pages=[None]), "p")) == []


def test_collect_tree_hashes_skips_non_dict_entries():
    tree = {"a": "pointer-string", "b": {"hash": "H1"}, "c": {"layers": [{"hash": "L1"}], "hash": "H2"}}
    hashes = sync.collect_tree_hashes(tree)
    assert "H1" in hashes and "L1" in hashes and "pointer-string" not in hashes


def test_ensure_objects_local_refuses_a_partial_tree(tmp_path):
    (tmp_path / ".av" / "objects").mkdir(parents=True)
    tree = {"f": {"hash": "ab" * 32}, "g": {"hash": "cd" * 32}}
    with pytest.raises(ValidationError, match="unavailable locally and on the server"):
        sync.ensure_objects_local(tmp_path, Reg(found={"ab" * 32}), tree)


def test_resolve_fetch_targets_rejects_unknown_layers():
    tree = {"m.safetensors": {"hash": "H", "layers": [{"name": "fc1", "hash": "L"}]}, "flat.bin": {"hash": "F"}}
    with pytest.raises(ValidationError, match="Unknown layer name.*Available: fc1"):
        sync.resolve_fetch_targets(tree, ["m.safetensors"], layer_names=["nope"])
    with pytest.raises(ValidationError, match="not layer-split"):
        sync.resolve_fetch_targets(tree, ["flat.bin"], layer_names=["nope"])
    chosen = sync.resolve_fetch_targets(tree, ["m.safetensors"], layer_names=["fc1"])
    assert list(chosen) == ["m.safetensors"]


def test_is_ancestor_handles_missing_commits_and_none_parents():
    commits = {"c": {"parents": ["b", None]}, "b": {"parents": ["a"]}, "a": {"parents": []}}
    assert sync.is_ancestor(commits.get, "a", "c") is True
    assert sync.is_ancestor(commits.get, "z", "c") is False
    assert sync.is_ancestor(commits.get, "a", "ghost") is False
    assert sync.is_ancestor(commits.get, "x", "x") is True


@pytest.fixture
def two_branch_repo(repo, monkeypatch):
    import python.av_engine.client as client_module

    monkeypatch.setattr(client_module.VaultClient, "server_available", lambda self: False)
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    run = CliRunner().invoke
    (repo / "a.txt").write_text("a")
    assert run(cli, ["add", "a.txt"]).exit_code == 0
    assert run(cli, ["commit", "-m", "one", "--no-upload"]).exit_code in (0, 13)
    assert run(cli, ["branch", "side"]).exit_code == 0
    assert run(cli, ["checkout", "side"]).exit_code == 0
    (repo / "b.txt").write_text("b")
    assert run(cli, ["add", "b.txt"]).exit_code == 0
    assert run(cli, ["commit", "-m", "two", "--no-upload"]).exit_code in (0, 13)
    assert run(cli, ["tag", "v1"]).exit_code == 0
    return repo


def test_queue_history_for_remote_and_push_queued_with_tags(two_branch_repo):
    from python.av_cli.core import load_pending_push
    from python.av_engine.tags_sync import load_pending_tags

    repo = two_branch_repo
    cfg_path = repo / ".av" / "config"
    cfg = json.loads(cfg_path.read_text())
    cfg.setdefault("remotes", {})["backup"] = {"url": "http://backup.invalid"}
    cfg_path.write_text(json.dumps(cfg))
    sync.queue_history_for_remote(repo, "backup")
    queued = [e for e in load_pending_push(repo) if e.get("remote") == "backup"]
    assert len(queued) >= 2 and any(e.get("ref_name") for e in queued)
    result = sync.push_queued(repo, remote="backup", all_tags=True)
    assert result["remote"] == "backup" and result["reachable"] is False
    assert any(e["name"] == "v1" and e.get("remote") == "backup" for e in load_pending_tags(repo))


def test_receive_tags_swallows_registry_errors(tmp_path):
    class Boom:
        def __getattr__(self, name):
            raise RuntimeError("down")

    assert sync.receive_tags(tmp_path, Boom(), {}) == []
