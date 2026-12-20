"""The commands the desktop Repository screen relies on: staged diff, branch deletion, the queued count."""
from __future__ import annotations


def commit(repo, av, name, content):
    (repo / name).write_text(content)
    av("add", name)
    return av.json("commit", "-m", name)["data"]["hash"]


def test_staged_diff_shows_what_the_next_commit_records(repo, av):
    commit(repo, av, "a.txt", "one\n")
    assert av.json("diff", "--staged")["data"]["artifacts"] == []
    (repo / "a.txt").write_text("two\n")
    (repo / "b.txt").write_text("new\n")
    av("add", "a.txt", "b.txt")
    data = av.json("diff", "--staged")["data"]
    assert data["target"] is None and data["base"]
    assert {(r["path"], r["status"]) for r in data["artifacts"]} == {("a.txt", "modified"), ("b.txt", "added")}
    assert "+two" in av("diff", "--staged").output
    only = av.json("diff", "--staged", "--", "b.txt")["data"]["artifacts"]
    assert [r["path"] for r in only] == ["b.txt"]
    av.json("diff", "--staged", "HEAD", code=15)


def test_deleting_a_branch_never_loses_the_current_one_or_unmerged_work(repo, av):
    head = commit(repo, av, "a", "a")
    av("branch", "same")
    av("branch", "ahead")
    av("checkout", "ahead")
    ahead = commit(repo, av, "b", "b")
    av.json("branch", "-d", "ahead", code=15)
    av("checkout", "main")
    assert "--force" in av.json("branch", "-d", "ahead", code=15)["error"]["message"]
    assert av.json("branch", "-d", "same")["data"] == {"deleted": "same", "was": head}
    assert av.json("branch", "-d", "ahead", "--force")["data"]["was"] == ahead
    assert [b["name"] for b in av.json("branch")["data"]["branches"]] == ["main"]
    av.json("branch", "-d", "gone", code=15)
    av.json("branch", "-d", code=15)
    av("show", ahead)  # the commit itself stays


def test_an_unborn_branch_can_be_deleted(repo, av):
    av("branch", "empty")
    assert "Deleted branch 'empty'" in av("branch", "-d", "empty").output


def test_status_counts_queued_pushes(repo, av):
    assert av.json("status")["data"]["queued"] == 0
    av("remote", "add", "origin", "http://registry.invalid")
    commit(repo, av, "a", "a")
    assert av.json("status")["data"]["queued"] == 1
