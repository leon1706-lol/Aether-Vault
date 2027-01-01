"""History comes in through the single commit writer: same input, same hashes, also after being stopped anywhere."""
import subprocess
import sys

import pytest
from click.testing import CliRunner

from python.av_cli import core
from python.av_engine.integrity import check
from python.av_cli.main import cli
from _engine_patch import patch_engine  # noqa: E402

MIG = "mig_0123abcd"


@pytest.fixture
def repo(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    monkeypatch.chdir(root)
    result = CliRunner().invoke(cli, ["init"])
    assert result.exit_code == 0, result.output
    core.save_config(root, dict(core.load_config(root), project_id="p1", project_name="p", remote_url=""))
    return root


def file(tmp_path, name, data):
    path = tmp_path / name
    path.write_bytes(data)
    return path


def revision(source_id, parents=(), changes=None, message=None, when="2020-05-01T12:00:00+02:00"):
    return core.ImportedCommit(source_id, tuple(parents), changes or {}, "Ada", when, message or source_id,
                               {"platform": "git", "revision": source_id})


def history(tmp_path, count=5):
    one = file(tmp_path, "one.py", b"print(1)\n")
    made = [revision("c0", changes={"a/one.py": one})]
    for number in range(1, count):
        made.append(revision(f"c{number}", [f"c{number - 1}"],
                             {f"f{number}.bin": file(tmp_path, f"f{number}", bytes([number]) * 100)}))
    return made


def read(repo, commit_hash):
    from python.av_engine import sync

    return sync.load_local_commit(repo, commit_hash)


def test_history_arrives_with_its_shape_and_nothing_else_moves(repo, tmp_path):
    one = file(tmp_path, "one", b"same")
    opened = []

    def content(key):
        return core.Content(key, lambda: opened.append(key) or one)

    revisions = [
        revision("root", changes={"x.bin": content("k"), "gone.bin": one}),
        revision("side", ["root"], {"y.bin": content("k"), "gone.bin": None}),
        revision("main", ["root"], {"z.py": one}),
        revision("merge", ["main", "side"], {"y.bin": content("k")}),
    ]
    seen = []
    before = sorted(p.relative_to(repo) for p in (repo / ".av" / "refs").rglob("*"))
    hashes = core.import_history(repo, revisions, migration_id=MIG, result_sink=lambda s, h: seen.append((s, h)))
    assert list(hashes) == ["root", "side", "main", "merge"] and seen == list(hashes.items())
    merge = read(repo, hashes["merge"])
    assert merge["parents"] == [hashes["main"], hashes["side"]]
    assert sorted(merge["tree"]) == ["gone.bin", "x.bin", "y.bin", "z.py"]
    assert merge["author"] == "Ada" and merge["timestamp"] == "2020-05-01T10:00:00+00:00"
    assert merge["imported_from"] == {"platform": "git", "revision": "merge", "migration": MIG}
    assert opened == ["k"]  # the same content is read once
    assert sorted(p.relative_to(repo) for p in (repo / ".av" / "refs").rglob("*")) == before
    assert core.load_pending_push(repo) == [] and not (repo / "x.bin").exists()
    assert core.Index(repo).entries == {}
    assert check(repo)["sound"]
    assert sorted(core.imported_commits(repo, MIG)) == sorted(hashes.values())


def test_the_same_input_gives_the_same_hashes(repo, tmp_path, monkeypatch):
    patch_engine(monkeypatch, "IMPORT_BATCH", 2)
    revisions = history(tmp_path, 40)  # more trees than are kept in memory
    revisions.append(revision("late", ["c0"], {"n": file(tmp_path, "n", b"n")}))
    first = core.import_history(repo, revisions, migration_id=MIG)
    again = core.import_history(repo, revisions, migration_id=MIG)
    assert again == first and len(core.imported_commits(repo, MIG)) == 41
    assert sorted(read(repo, first["late"])["tree"]) == ["a/one.py", "n"]
    assert not list((repo / ".av" / "migrations" / MIG / "history").glob("*.jsonl"))


def test_commits_that_were_there_before_are_not_counted_as_added(repo, tmp_path):
    revisions = history(tmp_path, 3)
    core.import_history(repo, revisions[:2], migration_id=MIG)
    other = "mig_ffffffff"
    hashes = core.import_history(repo, revisions, migration_id=other)
    assert len(set(core.imported_commits(repo, other))) == 3  # its own payloads name itself
    assert hashes


STOP = """
import os, sys
sys.path[:0] = {path!r}
from pathlib import Path
from python.av_cli import core
from av_engine import importhistory
importhistory.IMPORT_BATCH = 2
repo, where = Path(sys.argv[1]), sys.argv[2]
files = Path(sys.argv[3])
def revisions():
    previous = ()
    for number in range(6):
        if where == "source" and number == 5:
            os._exit(9)
        data = files / str(number)
        data.write_bytes(bytes([number]) * 10)
        yield core.ImportedCommit(str(number), previous, {{f"f{{number}}": data}}, "a", "2020-01-01T00:00:00Z", "m", {{}})
        previous = (str(number),)
if where in ("after-batch-file", "before-settle"):
    name = "_write_imported" if where == "after-batch-file" else "_settle_imported"
    setattr(importhistory, name, lambda *a: os._exit(9))
for k, v in core.import_history(repo, revisions(), migration_id="mig_0123abcd").items():
    print(k, v)
"""


@pytest.mark.parametrize("where", ["source", "after-batch-file", "before-settle"])
def test_stopped_anywhere_a_rerun_gives_the_same_commits(repo, tmp_path, where):
    files = tmp_path / "files"
    files.mkdir()
    script = tmp_path / "stop.py"
    script.write_text(STOP.format(path=sys.path), encoding="utf-8")

    def run(point):
        return subprocess.run([sys.executable, str(script), str(repo), point, str(files)], capture_output=True, text=True)

    assert run(where).returncode == 9
    finished = run("never")
    assert finished.returncode == 0, finished.stderr
    assert len(finished.stdout.split()) == 12 and check(repo)["sound"]
    assert len(core.imported_commits(repo, MIG)) == 6
    assert run("never").stdout == finished.stdout


def test_a_torn_commit_file_is_written_again(repo, tmp_path, monkeypatch):
    revisions = history(tmp_path, 3)
    patch_engine(monkeypatch, "_settle_imported", lambda *a: None)
    hashes = core.import_history(repo, revisions, migration_id=MIG)
    target = repo / ".av" / "commits" / f"{hashes['c2']}.json"
    target.write_bytes(b"\0\0")
    piece = next((repo / ".av" / "migrations" / MIG / "history").glob("*.jsonl"))
    piece.write_bytes(piece.read_bytes() + b'{"hash": "half')
    (piece.parent / "00000009.jsonl").write_bytes(b'[1]\n')
    monkeypatch.undo()
    monkeypatch.chdir(repo)
    assert core.import_history(repo, revisions, migration_id=MIG) == hashes
    assert check(repo)["sound"]


def test_wrong_input_is_refused(repo, tmp_path):
    one = file(tmp_path, "one", b"1")
    from python.av_engine import pointer

    stub = file(tmp_path, "stub", pointer._POINTER_MAGIC + b"...")
    for bad, needle in [
        ([revision("a"), revision("a")], "comes twice"),
        ([revision("b", ["a"])], "before its parent"),
        ([revision("a", when="2020-01-01T00:00:00")], "time zone"),
        ([revision("a", changes={"../x": one})], "unsafe"),
        ([revision("a", changes={"p": stub})], "pointer file"),
    ]:
        with pytest.raises(Exception, match=needle):
            core.import_history(repo, bad, migration_id=MIG)
    with pytest.raises(core.ValidationError, match="migration id"):
        core.import_history(repo, [], migration_id="../x")
    taken = core.import_history(repo, [revision("a", changes={"k": one})], migration_id=MIG)
    entry = read(repo, taken["a"])["tree"]["k"]
    hashes = core.import_history(repo, [revision("r", changes={"renamed": {"__entry__": entry}})], migration_id=MIG)
    assert read(repo, hashes["r"])["tree"] == {"renamed": entry}


def test_a_migration_ref_is_a_root(repo, tmp_path):
    hashes = core.import_history(repo, history(tmp_path, 2), migration_id=MIG)
    ref = repo / ".av" / "refs" / "migrations" / MIG / "main"
    ref.parent.mkdir(parents=True)
    ref.write_text(hashes["c1"], encoding="utf-8")
    assert check(repo)["sound"]
    ref.write_text("0" * 64, encoding="utf-8")
    assert not check(repo)["sound"]


def test_the_registry_payload_keeps_where_a_commit_came_from(repo, tmp_path):
    from av_server import server
    from python.av_engine import sync

    commit = read(repo, core.import_history(repo, history(tmp_path, 1), migration_id=MIG)["c0"])
    row = {"hash": commit["hash"], "payload": server._payload_out(server._commit_payload(commit, commit["hash"]))}
    back = sync.verified_payload(row)
    assert back["imported_from"] == commit["imported_from"] and back["hash"] == commit["hash"]


def test_verify_says_the_importer_signed_not_the_author(repo, tmp_path, monkeypatch):
    pytest.importorskip("cryptography")
    from python.av_core import signing

    signing.generate_keypair(repo)
    commit = core.import_history(repo, history(tmp_path, 1), migration_id=MIG)["c0"]
    monkeypatch.chdir(repo)
    plain = CliRunner().invoke(cli, ["registry", "verify", commit])
    assert plain.exit_code == 0, plain.output
    assert "not by the original author" in plain.output and "Imported from git" in plain.output
    machine = CliRunner().invoke(cli, ["--output", "json", "registry", "verify", commit])
    assert '"signed_by": "importer"' in machine.output
