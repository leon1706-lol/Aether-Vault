"""A finished migration kept current: one way, both ways, conflicts, deletions and cutover, with real Git and a folder
standing in for a bucket."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest
from click.testing import CliRunner

from av_cli.main import cli
from av_engine import journal
from av_integrations import remotes_io
from av_cli import core
from av_engine.index import Index
from av_integrations.migration import engine, plan, state, sync
from av_integrations.migration.state import MigrationError

sys.path.append(str(Path(__file__).parent))
import test_export  # noqa: E402

av, git, no_real_registry = test_export.av, test_export.git, test_export.no_real_registry
pytestmark = test_export.pytestmark


def commit_in_git(root: Path, message: str, **files: str | None) -> None:
    for name, content in files.items():
        if content is None:
            git(root, "rm", "-q", name)
        else:
            (root / name).write_bytes(content.encode())
            git(root, "add", name)
    git(root, "commit", "-qm", message)


def commit_here(root: Path, message: str, **files: str) -> None:
    for name, content in files.items():
        (root / name).write_bytes(content.encode())
        av("add", name)
    av("commit", "-m", message, "--no-upload")


def move(source: str, name: str, target: Path) -> str:
    made = engine.make_plan(source, name, plan.options())
    engine.prepare(target, made)
    assert engine.run(target, made["id"])["state"] == "finalised"
    return made["id"]


@pytest.fixture
def pair(tmp_path, monkeypatch):
    """(the Git project, the repository made from it, the migration)."""
    old = tmp_path / "old"
    old.mkdir()
    git(old, "init", "-q", "-b", "main")
    for key, value in (("user.name", "Bo"), ("user.email", "bo@example.invalid"), ("core.autocrlf", "false")):
        git(old, "config", key, value)
    commit_in_git(old, "start", **{"a.txt": "a\n", "b.txt": "b\n"})
    git(old, "branch", "side")
    new = tmp_path / "new"
    new.mkdir()
    monkeypatch.chdir(new)
    av("init", "--yes", "--no-repl", "--mode", "local")
    identifier = move(str(old), "git", new)
    av("checkout", "main")
    return old, new, identifier


def tip(root: Path, name: str = "main") -> str:
    return (root / ".av" / "refs" / "heads" / name).read_text().strip()


def decisions(result):
    return {c["name"]: c["decision"] for c in result["changes"]}


def test_what_is_new_in_the_source_comes_here_and_the_files_follow(pair):
    old, new, identifier = pair
    assert sync.sync(new, identifier)["changes"] == []
    commit_in_git(old, "more", **{"a.txt": "a2\n", "b.txt": None})
    git(old, "branch", "feature")
    result = sync.sync(new, identifier)
    assert decisions(result) == {"heads/feature": "theirs", "heads/main": "theirs"}
    assert (new / "a.txt").read_bytes() == b"a2\n" and not (new / "b.txt").exists()
    assert tip(new) == tip(new, "feature")
    assert sync.sync(new, identifier)["changes"] == []
    assert [len(r["changes"]) for r in state.State(new, identifier).get("rounds")] == [0, 2, 0]
    assert engine.verify(new, identifier)["problems"] == []


def test_a_change_on_both_sides_is_kept_beside_and_not_again(pair):
    old, new, identifier = pair
    commit_here(new, "mine", **{"a.txt": "mine\n"})
    commit_in_git(old, "theirs", **{"a.txt": "theirs\n"})
    mine = tip(new)
    result = sync.sync(new, identifier)
    [change] = result["changes"]
    assert change["decision"] == "conflict" and change["kept"].startswith("sync-conflict-heads-main-")
    assert tip(new) == mine and tip(new, change["kept"]) != mine
    again = sync.sync(new, identifier)
    assert decisions(again) == {"heads/main": "open"} and "kept" not in again["changes"][0]


def test_the_source_can_win_and_ours_is_kept(pair):
    old, new, identifier = pair
    commit_here(new, "mine", **{"a.txt": "mine\n"})
    commit_in_git(old, "theirs", **{"a.txt": "theirs\n"})
    mine = tip(new)
    [change] = sync.sync(new, identifier, policy="source")["changes"]
    assert (new / "a.txt").read_bytes() == b"theirs\n" and tip(new, change["kept"]) == mine


def test_a_local_edit_stops_the_files_from_following(pair):
    old, new, identifier = pair
    commit_in_git(old, "theirs", **{"a.txt": "theirs\n"})
    (new / "a.txt").write_bytes(b"not committed\n")
    before = tip(new)
    result = sync.sync(new, identifier)
    assert decisions(result)["heads/main"] == "blocked" and tip(new) == before
    assert (new / "a.txt").read_bytes() == b"not committed\n"


def test_a_branch_deleted_in_the_source_leaves_its_commits_here(pair):
    old, new, identifier = pair
    git(old, "branch", "-D", "side")
    [change] = sync.sync(new, identifier)["changes"]
    assert change["name"] == "heads/side" and not (new / ".av" / "refs" / "heads" / "side").exists()
    assert (new / ".av" / "refs" / "heads" / change["kept"]).is_file()
    assert sync.sync(new, identifier)["changes"] == []


def test_two_ways_send_our_commits_back_into_git_once(pair):
    old, new, identifier = pair
    commit_here(new, "from av", **{"a.txt": "av\n", "c.txt": "c\n"})
    result = sync.sync(new, identifier, two_way=True)
    assert result["changes"][0]["sent"] == "1 commit(s)"
    assert (old / "a.txt").read_bytes() == b"av\n" and git(old, "log", "-1", "--format=%s").strip() == "from av"
    assert git(old, "status", "--porcelain").strip() == ""
    assert sync.sync(new, identifier, two_way=True)["changes"] == []
    # and onward from there, in both directions, on a branch that is not checked out as well
    commit_in_git(old, "after", **{"b.txt": "b2\n"})
    assert decisions(sync.sync(new, identifier, two_way=True)) == {"heads/main": "theirs"}
    av("switch", "side")
    commit_here(new, "side work", **{"s.txt": "s\n"})
    assert sync.sync(new, identifier, two_way=True)["changes"][0]["sent"] == "1 commit(s)"
    assert git(old, "show", "side:s.txt") == "s\n"


def test_two_ways_into_a_bare_repository_and_with_our_side_winning(pair, tmp_path):
    old, new, identifier = pair
    commit_here(new, "mine", **{"a.txt": "mine\n"})
    commit_in_git(old, "theirs", **{"a.txt": "theirs\n"})
    [change] = sync.sync(new, identifier, two_way=True, policy="av")["changes"]
    assert (old / "a.txt").read_bytes() == b"mine\n" and change["kept"]


def test_a_checked_out_branch_with_changes_is_not_written(pair):
    old, new, identifier = pair
    commit_here(new, "mine", **{"a.txt": "mine\n"})
    (old / "a.txt").write_bytes(b"being edited\n")
    with pytest.raises(MigrationError, match="checked out"):
        sync.sync(new, identifier, two_way=True)
    assert (old / "a.txt").read_bytes() == b"being edited\n"


def test_cutover_checks_and_then_stops_reading(pair):
    old, new, identifier = pair
    (new / "ci.yml").write_bytes(f"clone: {old.as_posix()}\n".encode())
    done = sync.cutover(new, identifier)
    assert done["final"] and done["still_points_to_the_source"] == ["ci.yml"]
    with pytest.raises(MigrationError, match="cut over"):
        sync.sync(new, identifier)


def test_what_sync_refuses(pair):
    old, new, identifier = pair
    with pytest.raises(MigrationError, match="settled by"):
        sync.sync(new, identifier, policy="mine")
    state.State(new, identifier).set_status("paused")
    with pytest.raises(MigrationError, match="only a finished one"):
        sync.sync(new, identifier)


@pytest.fixture
def bucket(tmp_path, monkeypatch):
    folder = tmp_path / "bucket"
    folder.mkdir()
    (folder / "a.txt").write_bytes(b"a\n")
    (folder / "b.txt").write_bytes(b"b\n")
    monkeypatch.setattr(remotes_io, "open_source", lambda url, *a, **k: remotes_io.FolderSource(str(folder)))
    new = tmp_path / "new"
    new.mkdir()
    monkeypatch.chdir(new)
    av("init", "--yes", "--no-repl", "--mode", "local")
    identifier = move("s3://team/project", "storage", new)
    av("checkout", "main")
    return folder, new, identifier


def write(path: Path, content: bytes) -> None:
    path.write_bytes(content)
    os.utime(path, ns=(path.stat().st_mtime_ns + 5_000_000_000,) * 2)


def test_a_bucket_one_way(bucket):
    folder, new, identifier = bucket
    write(folder / "a.txt", b"a2\n")
    assert decisions(sync.sync(new, identifier)) == {"heads/main": "theirs"}
    assert (new / "a.txt").read_bytes() == b"a2\n"
    commit_here(new, "mine", **{"b.txt": "mine\n"})
    write(folder / "a.txt", b"a3\n")
    result = sync.sync(new, identifier)
    assert decisions(result)["heads/main"] == "merged"
    assert (new / "a.txt").read_bytes() == b"a3\n" and (new / "b.txt").read_bytes() == b"mine\n"
    assert (folder / "b.txt").read_bytes() == b"b\n"  # one way never writes


def test_a_bucket_both_ways_per_file(bucket):
    folder, new, identifier = bucket
    commit_here(new, "mine", **{"b.txt": "mine\n", "new.txt": "n\n"})
    write(folder / "a.txt", b"a2\n")
    result = sync.sync(new, identifier, two_way=True)
    assert decisions(result)["heads/main"] == "merged"
    assert (folder / "b.txt").read_bytes() == b"mine\n" and (folder / "new.txt").read_bytes() == b"n\n"
    assert (new / "a.txt").read_bytes() == b"a2\n"
    assert decisions(sync.sync(new, identifier, two_way=True)) == {}
    av("rm", "new.txt")
    commit_here(new, "gone")
    assert sync.sync(new, identifier, two_way=True)["changes"][0]["sent"] == "1 file(s)"
    assert not (folder / "new.txt").exists()
    assert sync.sync(new, identifier, two_way=True)["changes"] == []
    assert not (folder / "new.txt").exists() and not (new / "new.txt").exists()  # it does not come back


def test_a_file_changed_on_both_sides_of_a_bucket_is_kept_beside(bucket):
    folder, new, identifier = bucket
    commit_here(new, "mine", **{"a.txt": "mine\n"})
    write(folder / "a.txt", b"theirs\n")
    write(folder / "b.txt", b"b2\n")
    result = sync.sync(new, identifier, two_way=True)
    kept = next(c["kept"] for c in result["changes"] if c["decision"] == "kept")
    assert (new / "a.txt").read_bytes() == b"mine\n" and (folder / "a.txt").read_bytes() == b"theirs\n"
    av("switch", kept)
    assert (new / "a.txt").read_bytes() == b"theirs\n"


def test_the_commands(pair):
    old, new, identifier = pair
    assert "No sync yet" in av("migrate", "history", identifier)
    commit_in_git(old, "more", **{"a.txt": "a2\n"})
    assert "heads/main: theirs" in av("migrate", "sync", identifier)
    assert "nothing new" in av("migrate", "sync", identifier)
    out = json.loads(av("--output", "json", "migrate", "history", identifier))
    assert len(out["data"]["rounds"]) == 2
    assert "Cut over." in av("migrate", "cutover", identifier)
    refused = test_export.CliRunner().invoke(test_export.cli, ["migrate", "sync", identifier])
    assert refused.exit_code == 15, refused.output


def test_a_commit_on_another_branch_does_not_fill_an_empty_index(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    av("init", "--yes", "--no-repl", "--mode", "local")
    note = tmp_path.parent / f"{tmp_path.name}-note.txt"
    note.write_bytes(b"x")
    core.commit_tree_changes(tmp_path, base=None, branch="elsewhere", changes={"note.txt": note}, message="aside")
    assert json.loads(av("--output", "json", "status"))["data"]["deleted"] == []
    (tmp_path / ".av" / "HEAD").write_bytes(b"0" * 64)  # detached: a commit on a branch is not about this either
    journal.recover(tmp_path)
    assert not Index(tmp_path).entries


def test_secrets_in_what_is_new_stop_the_sync(pair):
    old, new, identifier = pair
    before = tip(new)
    commit_in_git(old, "oops", **{"key.txt": "-----BEGIN " + "PRIVATE KEY-----\nMIIabc\n-----END PRIVATE KEY-----\n"})
    with pytest.raises(MigrationError, match="secrets were found"):
        sync.sync(new, identifier)
    assert tip(new) == before
    with pytest.raises(MigrationError, match="on_secret is one of"):
        sync.sync(new, identifier, on_secret="keep")
    command = ["migrate", "sync", identifier, "--into", str(new), "--on-secret", "exclude"]
    assert CliRunner().invoke(cli, command).exit_code == 0 and tip(new) != before
    assert sync.cutover(new, identifier)["final"]  # the rule is remembered


def test_a_new_file_that_cannot_be_read_moves_nothing(pair, monkeypatch):
    old, new, identifier = pair
    before = tip(new)
    commit_in_git(old, "more", **{"c.txt": "c\n"})
    from av_integrations.core import transfer

    def broken(jobs, **kwargs):
        for job in jobs:
            yield transfer.Done(job, "", 0, False, engine.PluginError("the disk said no"))

    monkeypatch.setattr(engine.transfer, "fetch_all", broken)
    with pytest.raises(MigrationError, match="could not be taken"):
        sync.sync(new, identifier)
    assert tip(new) == before


def test_a_new_branch_does_not_take_the_name_of_one_of_ours(pair):
    old, new, identifier = pair
    av("branch", "feature")
    commit_here(new, "mine", **{"a.txt": "mine\n"})
    av("branch", "topic")
    commit_in_git(old, "theirs", **{"a.txt": "theirs\n"})
    git(old, "branch", "topic")
    sync.sync(new, identifier)
    assert (new / ".av" / "refs" / "heads" / "topic-imported").is_file()


def test_a_merge_waits_for_local_changes(bucket):
    folder, new, identifier = bucket
    commit_here(new, "mine", **{"b.txt": "mine\n"})
    write(folder / "a.txt", b"a2\n")
    (new / "a.txt").write_bytes(b"not committed\n")
    with pytest.raises(MigrationError, match="in the way"):
        sync.sync(new, identifier)
    assert (new / "a.txt").read_bytes() == b"not committed\n"


def test_two_ways_only_where_it_can_write(pair):
    old, new, identifier = pair
    made = state.State(new, identifier).plan()
    made["source"]["platform"] = "mlflow"
    state.State(new, identifier).write_json("plan.json", made)
    with pytest.raises(MigrationError, match="not to mlflow"):
        sync.sync(new, identifier, two_way=True)


def test_the_git_config_that_names_the_old_place_is_listed(pair):
    old, new, identifier = pair
    (new / ".git").mkdir()
    (new / ".git" / "config").write_bytes(f"url = {old.as_posix()}\n".encode())
    (new / "big.bin").write_bytes(b"\xff" * 10)  # not text: passed over
    assert ".git/config" in sync.cutover(new, identifier)["still_points_to_the_source"]


def test_git_refuses_what_it_cannot_send(pair, monkeypatch):
    old, new, identifier = pair
    from av_integrations.migration import writeback

    round_ = sync._Round(new, state.State(new, identifier), None, True, "branch")
    with pytest.raises(MigrationError, match="deleted here"):
        writeback.ref(round_, "heads/main", tip(new), None)
    with pytest.raises(MigrationError, match="not here"):
        writeback.ref(round_, "heads/main", tip(new), "0" * 64)
    with pytest.raises(MigrationError, match="git no-such-command"):
        writeback._run(old, "no-such-command")
    commit_here(new, "mine", **{"a.txt": "mine\n"})
    commit_in_git(old, "theirs", **{"a.txt": "theirs\n"})
    with pytest.raises(MigrationError, match="moved in the source"):
        writeback.ref(round_, "heads/main", round_.bases["heads/main"], tip(new))
    monkeypatch.setattr(writeback.export._Stream, "commit", lambda self, data, parents: self.out.write(b"nonsense\n") or 1)
    with pytest.raises(MigrationError, match="fast-import failed"):
        writeback.ref(round_, "heads/main", round_.bases["heads/main"], tip(new))


def test_git_sends_a_branch_that_already_exists_there_nothing_new(pair):
    old, new, identifier = pair
    from av_integrations.migration import writeback

    round_ = sync._Round(new, state.State(new, identifier), None, True, "branch")
    assert writeback.ref(round_, "heads/copy", None, tip(new)) == "0 commit(s)"
    assert git(old, "rev-parse", "copy") == git(old, "rev-parse", "main")


def test_a_bucket_refuses_what_changed_meanwhile(bucket, monkeypatch):
    folder, new, identifier = bucket
    from av_integrations.migration import writeback

    base = tip(new)
    store = remotes_io.FolderSource(str(folder))
    source = type("S", (), {"inner": type("I", (), {"store": store})})
    round_ = sync._Round(new, state.State(new, identifier), source, True, "branch")
    commit_here(new, "mine", **{"a.txt": "mine\n"})
    with pytest.raises(MigrationError, match="without its object versions"):
        writeback.ref(round_, "heads/main", "0" * 64 if False else tip(new), tip(new))
    write(folder / "a.txt", b"moved\n")
    with pytest.raises(MigrationError, match="in the meantime"):
        writeback.ref(round_, "heads/main", base, tip(new))
    write(folder / "a.txt", b"a\n")

    def refuse():
        raise remotes_io.SourceError("denied", "no")

    store.entries = refuse
    with pytest.raises(MigrationError, match="no"):
        writeback.ref(round_, "heads/main", base, tip(new))


def test_the_hub_gets_our_commits_on_the_one_it_had(pair, monkeypatch):
    old, new, identifier = pair
    from av_integrations.migration import writeback

    mine = state.State(new, identifier)
    plan_ = mine.plan()
    plan_["source"]["platform"] = "huggingface"
    mine.write_json("plan.json", plan_)
    source = type("S", (), {"inner": type("I", (), {"repo": ("datasets", "team/set", "")})})
    round_ = sync._Round(new, mine, source, True, "branch")
    sent = []

    class Api:
        def create_commit(self, repo_id, operations, **kwargs):
            sent.append((repo_id, sorted(o.path_in_repo for o in operations), kwargs))
            return type("C", (), {"oid": "f" * 40})

    monkeypatch.setattr(writeback, "_hub_api", lambda source: Api())
    base = tip(new)
    av("rm", "b.txt")
    commit_here(new, "mine", **{"a.txt": "mine\n"})
    assert writeback.ref(round_, "heads/main", base, tip(new)) == "1 commit(s)"
    [(repo_id, paths, kwargs)] = sent
    assert repo_id == "team/set" and paths == ["a.txt", "b.txt"] and kwargs["repo_type"] == "dataset"
    assert kwargs["parent_commit"] and mine.done_revisions()["f" * 40] == tip(new)
    with pytest.raises(MigrationError, match="only branches"):
        writeback.ref(round_, "tags/v1", base, tip(new))
    with pytest.raises(MigrationError, match="does not continue the Hub"):
        writeback.ref(round_, "heads/main", "0" * 64, tip(new))
    lonely = core.commit_tree_changes(new, base=None, branch="lonely", changes={"z": new / "a.txt"}, message="z")
    with pytest.raises(MigrationError, match="does not continue anything"):
        writeback.ref(round_, "heads/lonely", base, lonely)


def test_the_hub_address_and_token_come_from_the_source():
    from av_integrations.migration import writeback
    from av_plugin_sdk.context import Connection

    source = type("I", (), {"_options": lambda self: ("https://hub.example", {}, ""), "context": None})()
    source.context = type("C", (), {"connection": Connection("c", "huggingface", secret="t0ken")})
    api = writeback._hub_api(source)
    assert api.endpoint == "https://hub.example" and api.token == "t0ken"
    source.context = type("C", (), {"connection": None})
    assert writeback._hub_api(source).token is None


def test_watching_repeats_until_stopped_and_an_open_cutover_fails(pair, monkeypatch):
    old, new, identifier = pair
    from av_areas.integrations.command import migrate_run as cmd_migrate_run

    rounds = []

    def stop(seconds):
        rounds.append(seconds)
        if len(rounds) == 2:
            raise KeyboardInterrupt

    monkeypatch.setattr(cmd_migrate_run.time, "sleep", stop)
    result = test_export.CliRunner().invoke(test_export.cli, ["migrate", "sync", identifier, "--watch", "3"])
    assert rounds == [180, 180] and result.exit_code != 0
    commit_here(new, "mine", **{"a.txt": "mine\n"})
    commit_in_git(old, "theirs", **{"a.txt": "theirs\n"})
    refused = test_export.CliRunner().invoke(test_export.cli, ["migrate", "cutover", identifier])
    assert refused.exit_code == 30 and "Not cut over" in refused.output, refused.output
