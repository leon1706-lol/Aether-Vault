"""The engine against a source held in memory: finishing, stopping, failing, secrets, rollback and the proof."""
from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest
from click.testing import CliRunner

from av_engine import accounts_store
from av_engine import journal
from av_engine import tags_sync
from av_cli import core
from av_cli.main import cli
from av_integrations import adapters
from av_integrations.migration import engine, explain, plan, proof, report, runs, state, verifier
from av_integrations.core import transfer
from av_plugin_sdk import certificate as checker
from av_plugin_sdk.errors import AuthError, Damaged, NotFound
from av_plugin_sdk.types import FileItem, Identity, MetricPoint, MetricSeries, RunRecord

sys.path.append(str(Path(__file__).parent))
from fake_source import Fake, revision  # noqa: E402

TOKEN = b'token = "hf_' + b"a1B2c3D4" * 5 + b'"\n'
AT = "fake://somewhere"


@pytest.fixture
def fake(monkeypatch):
    class Source(Fake):
        history = [revision("one", {"a.txt": b"alpha\n", "old": b"gone"}, refs=("heads/side",)),
                   revision("two", {"a.txt": b"beta\n", "d/b.bin": b"\0" * 9}, parents=("one",),
                            refs=("heads/main", "tags/v 1"), committer=Identity("Cy"), author=Identity("Bo"))]
        broken: dict = {}

    monkeypatch.setitem(adapters.SOURCES, "fake", Source)
    return Source


def approve(root, **chosen):
    made = engine.make_plan(AT, "fake", plan.options(**chosen))
    engine.prepare(root, made)
    return made["id"]


def head(root, ref="refs/heads/main"):
    return json.loads((root / ".av" / "commits" / f"{(root / '.av' / ref).read_text().strip()}.json").read_text())


def test_whole_life(tmp_path, fake):
    seen = []
    made = engine.make_plan(AT, "fake", plan.options())
    assert made["revisions"] == 2 and made["estimate"]["seconds"][0] >= 0 and made["bytes"] == 6 + 4 + 5 + 9
    identifier = engine.prepare(tmp_path, made).id
    assert engine.prepare(tmp_path, made).id == identifier  # the same plan finds its state
    done = engine.run(tmp_path, identifier, progress=lambda *a: seen.append(a))
    assert done["state"] == "finalised" and done["counts"]["preserved"] == 4 and seen
    assert not journal.pending(tmp_path)  # nothing an older av could replay into its index
    commit = head(tmp_path)
    assert sorted(commit["tree"]) == ["a.txt", "d/b.bin"] and commit["author"] == "Bo" and commit["tags"] == ["v 1"]
    assert commit["imported_from"]["committer"]["name"] == "Cy" and done["refs"]["tags/v 1"] == "refs/tags/v-1"
    document = json.loads((tmp_path / ".av" / "migrations" / identifier / "certificate.json").read_text())
    assert checker.check(document) == [] and document["body"]["checked_how"] == verifier.SAME_INTERFACE
    assert document["body"]["result"] == "complete_with_exceptions"
    assert proof.load_manifest(state.State(tmp_path, identifier)).counts()["files"] == 4
    assert engine.verify(tmp_path, identifier, against_source=True)["source_unchanged"] is True
    assert engine.history(tmp_path)[0]["state"] == "finalised"
    with pytest.raises(state.MigrationError, match="is finalised"):
        engine.run(tmp_path, identifier)
    with pytest.raises(state.MigrationError, match="rollback"):
        engine.cancel(tmp_path, identifier)
    with pytest.raises(state.MigrationError, match="not running"):
        engine.pause(tmp_path, identifier)
    assert engine.rollback(tmp_path, identifier)["state"] == "rolled_back"
    assert not list((tmp_path / ".av" / "commits").glob("*.json"))
    assert not (tmp_path / ".av" / "refs" / "heads" / "side").exists()
    with pytest.raises(state.MigrationError, match="not finished"):
        engine.rollback(tmp_path, identifier)
    with pytest.raises(state.MigrationError, match="only a finished one"):
        engine.verify(tmp_path, identifier)


def test_names_that_are_taken_and_refs_that_moved(tmp_path, fake):
    core._init_repo_structure(tmp_path)
    for name in ("main", "main-imported"):
        (tmp_path / ".av" / "refs" / "heads" / name).write_text("f" * 64)
    identifier = approve(tmp_path)
    done = engine.run(tmp_path, identifier)
    assert done["refs"]["heads/main"] == "refs/heads/main-imported-2"
    (tmp_path / ".av" / done["refs"]["heads/main"]).write_text("e" * 64)
    with pytest.raises(state.MigrationError, match="moved since"):
        engine.rollback(tmp_path, identifier)


def test_a_source_that_changed(tmp_path, fake):
    identifier = approve(tmp_path)
    fake.history = fake.history[:1]
    with pytest.raises(state.MigrationError, match="no longer holds two"):
        engine.run(tmp_path, identifier)
    other = engine.make_plan(AT, "fake", plan.options())
    other["id"], other["hash"] = identifier, other["hash"]
    with pytest.raises(state.MigrationError, match="changed after it was made"):
        engine.prepare(tmp_path, other)
    stored = state.State(tmp_path, identifier).plan()
    state.State(tmp_path, identifier).write_json("plan.json", {**stored, "hash": "0" * 64})
    fake.history = [revision("one", {"a.txt": b"alpha\n"}, refs=("heads/main",))]
    again = engine.make_plan(AT, "fake", plan.options())
    state.State(tmp_path, again["id"], create=True).write_json("plan.json", {**again, "hash": "1" * 64})
    with pytest.raises(state.MigrationError, match="another plan"):
        engine.prepare(tmp_path, again)


def test_a_failed_file_is_tried_again_or_accepted(tmp_path, fake):
    identifier = approve(tmp_path)
    fake.broken = {"a.txt": Damaged("cut off")}
    done = engine.run(tmp_path, identifier)
    assert done["state"] == "incomplete" and done["counts"]["failed"] == 2
    fake.broken = {}
    assert engine.run(tmp_path, identifier)["state"] == "finalised"
    second = tmp_path / "second"
    second.mkdir()
    identifier = approve(second)
    fake.broken = {"d/b.bin": NotFound("not there")}
    done = engine.run(second, identifier, accept_failed=("d/*",))
    assert done["state"] == "finalised" and done["counts"]["failed"] == 1
    body = json.loads((second / ".av" / "migrations" / identifier / "certificate.json").read_text())["body"]
    assert body["result"] == "complete_with_exceptions" and body["open"]


def test_an_error_pauses_and_says_what_is_safe(tmp_path, fake, monkeypatch):
    identifier = approve(tmp_path)
    monkeypatch.setattr(engine.transfer, "need_space", _raise(OSError("disk gone")))
    with pytest.raises(state.MigrationError, match="disk gone. What was copied is kept"):
        engine.run(tmp_path, identifier)
    assert state.State(tmp_path, identifier).status == "paused"


def _raise(error):
    def raising(*_args, **_kwargs):
        raise error

    return raising


def test_pause_and_cancel(tmp_path, fake):
    identifier = approve(tmp_path)
    def asks_to_pause(path, content):
        if state.State(tmp_path, identifier).status == "running":
            engine.pause(tmp_path, identifier)
        return content

    fake.changing = staticmethod(asks_to_pause)
    assert engine.run(tmp_path, identifier)["state"] == "paused"
    del fake.changing
    with state.State(tmp_path, identifier).db() as db:
        assert db.execute("SELECT count(*) FROM items").fetchone()[0]
    engine.cancel(tmp_path, identifier)
    assert state.State(tmp_path, identifier).status == "cancelled"


def test_only_one_runner(tmp_path, fake):
    identifier = approve(tmp_path)
    with engine._only_runner(state.State(tmp_path, identifier)):
        with pytest.raises(state.MigrationError, match="another process"):
            engine.run(tmp_path, identifier)


def test_a_crash_while_finalising_is_finished_next_time(tmp_path, fake, monkeypatch):
    identifier = approve(tmp_path)
    monkeypatch.setattr(engine.refs, "write_ref", _raise(KeyboardInterrupt()))
    with pytest.raises(KeyboardInterrupt):
        engine.run(tmp_path, identifier)
    monkeypatch.undo()
    monkeypatch.setitem(adapters.SOURCES, "fake", fake)
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    assert (tmp_path / ".av" / "migrations" / identifier / "finalize.json").is_file()
    assert engine.run(tmp_path, identifier)["state"] == "finalised"


@pytest.mark.parametrize("action", ["exclude", "redact", "import"])
def test_secrets_wait_for_a_decision(tmp_path, fake, action):
    fake.history = [revision("one", {"conf.py": b"x = 1\n"}),
                    revision("two", {"conf.py": TOKEN, "mail.txt": b"a@example.org\n"}, parents=("one",),
                             refs=("heads/main",))]
    identifier = approve(tmp_path)
    waiting = engine.run(tmp_path, identifier)
    assert waiting["state"] == "paused" and waiting["secrets"][0]["kind"] == "hugging face token"
    assert "waits for a decision" in report.markdown(waiting) and "hf_a1" not in json.dumps(waiting)
    with pytest.raises(state.MigrationError, match="on_secret"):
        engine.run(tmp_path, identifier, on_secret="maybe")
    done = engine.run(tmp_path, identifier, on_secret=action)
    assert done["state"] == "finalised" and done["secrets"] == []
    tree = head(tmp_path)["tree"]
    if action == "exclude":
        assert sorted(tree) == ["mail.txt"] and done["counts"]["unsupported"] == 1
    else:
        assert done["counts"]["converted"] == (1 if action == "redact" else 0)
        stored = (tmp_path / ".av" / "objects")
        holds = any(b"hf_a1" in f.read_bytes() for f in stored.rglob("*") if f.is_file())
        assert holds is (action == "import")
    assert engine.verify(tmp_path, identifier)["problems"] == []


def test_a_source_without_hashes_is_read_twice(tmp_path, fake):
    fake.hashed = False
    identifier = approve(tmp_path)
    assert engine.run(tmp_path, identifier)["verified"] == 4
    other = tmp_path / "other"
    other.mkdir()
    counter = iter(range(1000))
    identifier = approve(other)
    fake.changing = staticmethod(lambda path, content: content[:-1] + bytes([next(counter) % 250]))
    done = engine.run(other, identifier)
    assert done["state"] == "incomplete" and "two reads" in done["open"][0]["reason"]


def test_verification_levels(tmp_path, fake):
    for level, checked in (("none", 0), ("sample", 4)):
        root = tmp_path / level
        root.mkdir()
        identifier = approve(root, verify=level)
        done = engine.run(root, identifier)
        assert done["state"] == "finalised" and done["checked"] is (level != "none")
        body = json.loads((root / ".av" / "migrations" / identifier / "certificate.json").read_text())["body"]
        assert body["verification"]["done"] == checked and any(level in e["reason"] for e in body["exceptions"])
    assert "Not verified" in report.markdown(report.build(state.State(tmp_path / "none", state.known(tmp_path / "none")[0])))


def test_a_damaged_object_is_found(tmp_path, fake, monkeypatch):
    identifier = approve(tmp_path)
    real = engine.object_is_sound
    monkeypatch.setattr(engine, "object_is_sound", lambda *a: False)
    done = engine.run(tmp_path, identifier)
    assert done["state"] == "incomplete" and "differs from the source" in done["open"][0]["reason"]
    monkeypatch.setattr(engine, "object_is_sound", real)
    assert engine.run(tmp_path, identifier)["state"] == "finalised"
    monkeypatch.setattr(verifier, "object_is_sound", lambda *a: False)
    result = engine.verify(tmp_path, identifier)
    assert result["problems"] and result["problems"][0]["reason"] == "the stored object is damaged"


def test_much_metadata_goes_into_a_file(tmp_path, fake):
    fake.history = [revision("one", {"a": b"1"}, refs=("heads/main",), extra={"notes": "x" * 70_000})]
    identifier = approve(tmp_path)
    engine.run(tmp_path, identifier)
    kept = [name for name in head(tmp_path)["tree"] if name.startswith(".av-import/")]
    assert len(kept) == 1


def test_names_no_system_takes_are_left_out(tmp_path, fake):
    fake.history = [revision("one", {"../up": b"1", "ok": b"2", "NUL": b"3"}, refs=("heads/main",))]
    made = engine.make_plan(AT, "fake", plan.options())
    refused = ["../up", "NUL"] if os.name == "nt" else ["../up"]
    assert [e["path"] for e in made["left_out"]] == refused
    assert any(w["code"] == "path" for w in made["warnings"]) is (os.name != "nt")
    engine.prepare(tmp_path, made)
    assert engine.run(tmp_path, made["id"])["counts"]["unsupported"] == len(refused)


def test_plan_rules(fake, monkeypatch):
    with pytest.raises(state.MigrationError, match="unknown options"):
        plan.options(speed=1)
    with pytest.raises(state.MigrationError, match="verify is one of"):
        plan.options(verify="maybe")
    snapshot = engine.make_plan(AT, "fake", plan.options(mode="snapshot"))
    assert snapshot["revisions"] == 2 and engine.make_plan(AT, "fake", plan.options(since="2000"))["revisions"] == 2
    with pytest.raises(state.MigrationError, match="not a migration-plan"):
        plan.validate({})
    fake.history = [revision("a", {}, parents=("b",)), revision("b", {}, parents=("a",))]
    with pytest.raises(state.MigrationError, match="cannot be followed"):
        engine.make_plan(AT, "fake", plan.options())
    fake.history = [revision("a", {}), revision("b", {})]
    with pytest.raises(state.MigrationError, match="too many"):
        plan.ordered(fake(), plan.options(), plan.Limits(files=1))
    fake.history = [revision("a", {})]
    assert engine.make_plan(AT, "fake", plan.options())["estimate"] == {"seconds": [0, 1]}
    fake.history = [revision("a", {"empty": b""})]
    assert engine.make_plan(AT, "fake", plan.options())["estimate"] == {"seconds": [0, 1]}


def test_state_rules(tmp_path):
    with pytest.raises(state.MigrationError, match="not a migration id"):
        state.State(tmp_path, "x")
    with pytest.raises(state.MigrationError, match="no migration"):
        state.State(tmp_path, "mig_00000000")
    made = state.State(tmp_path, "mig_00000000", create=True)
    with pytest.raises(ValueError):
        made.set_status("strange")
    assert made.status == "planned" and state.known(tmp_path) == []


def test_connections_are_used_by_name_only(tmp_path, monkeypatch):
    monkeypatch.setenv("TOKEN_FOR_TEST", "made-up")
    accounts_store.add_connection("here", "s3", "https://s3.example", reference="env:TOKEN_FOR_TEST",
                                  allow_private=True)
    source = engine.open_source("folder", str(tmp_path), "here")
    assert source.inner.context.connection.secret == "made-up"
    assert source.inner.context.connection.options == {"allow_private": "true"}
    accounts_store.add_connection("plain", "s3")
    assert engine.open_source("huggingface", "https://huggingface.co/a/b", "plain").inner.context.connection.secret == ""
    with pytest.raises(state.MigrationError, match="no connection"):
        engine.open_source("folder", str(tmp_path), "none")


def test_a_folder_is_recognised_and_checked_from_disk(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # a relative path; the temporary folder may be on another drive than the checkout
    source, into = tmp_path / "source", tmp_path / "into"
    source.mkdir()
    into.mkdir()
    (source / "w.bin").write_bytes(b"weights")
    made = engine.make_plan(os.path.relpath(source), chosen=None)
    assert made["adapter"]["name"] == "folder" and made["source"]["location"] == str(source.resolve())
    again = engine.make_plan(os.path.relpath(source), "folder")
    assert again["hash"] == made["hash"]
    engine.prepare(into, made)
    engine.run(into, made["id"])
    assert engine.verify(into, made["id"])["how"] == "read from disk"
    (source / "w.bin").write_bytes(b"changed")
    assert engine.verify(into, made["id"])["problems"][0]["reason"] == "the source holds other content"
    (source / "w.bin").unlink()
    assert "cannot be read" in engine.verify(into, made["id"])["problems"][0]["reason"]
    items = state.State(into, made["id"]).items()
    mapping = state.State(into, made["id"]).done_revisions()
    assert "does not hold" in verifier.check(into, {}, items, "none", "")["problems"][0]["reason"]
    other = [{**items[0], "sha256": "0" * 64}, {**items[0], "transferred": 0}]
    assert "other content" in verifier.check(into, mapping, other, "none", "")["problems"][0]["reason"]


def test_a_reader_knows_only_what_the_revision_holds(fake):
    source = engine.source_for(engine.make_plan(AT, "fake", plan.options()))
    read = engine._reader(source)
    assert read("one", "old").read() == b"gone" and read("one", "nothing") is None


def test_the_verifier_uses_no_adapter_code():
    text = Path(verifier.__file__).read_text(encoding="utf-8")
    assert "adapters" not in text.split('"""', 2)[2]
    assert runs.PREFIX == "run:"


def test_runs_become_history(tmp_path, fake):
    points = (MetricPoint(0, 1.0), MetricPoint(1, 0.5, "2026-01-01T00:00:00+00:00"))
    model = FileItem("model.bin", 7, key="file:weights")
    assert runs._documents(RunRecord("x"))["metrics.jsonl"] == b""
    fake.history = []
    fake.records = [
        RunRecord("r1", "first", "exp", "finished", "2026-01-01T00:00:00+00:00", "", {"lr": 0.1}, {},
                  (MetricSeries("loss", points), MetricSeries("nothing", ())), (model,)),
        RunRecord("r2", experiment="exp", ended="2026-01-02T00:00:00+00:00"),
        RunRecord("r3"),
    ]
    made = engine.make_plan(AT, "fake", plan.options(mode="snapshot"))
    assert made["revisions"] == 3
    engine.prepare(tmp_path, made)
    done = engine.run(tmp_path, made["id"])
    assert done["state"] == "finalised"
    commit = head(tmp_path, "refs/heads/imported-fake-exp")
    assert sorted(commit["tree"]) == ["runs/r1/artifacts/model.bin", "runs/r1/metrics.jsonl", "runs/r1/run.json",
                                      "runs/r2/metrics.jsonl", "runs/r2/run.json"]
    assert commit["tags"] == ["run:r2"] and "imported-fake-default" in str(done["refs"])
    first = json.loads((tmp_path / ".av" / "commits" / f"{commit['parents'][0]}.json").read_text())
    assert first["metrics"] == {"loss": 0.5}
    assert engine.verify(tmp_path, made["id"])["problems"] == []
    kept = report.build(state.State(tmp_path, made["id"]))
    assert kept["meaning"] == {"total": 3, "problems": [], "links": []}
    assert kept["health"] == {"score": 100, "open": 0, "parts": {
        "completeness": 100, "verification": 100, "meaning": 100, "dependencies": 100}}
    # a source that now says something else about a run: found, named, and the health drops below 90
    fake.records = [replace(fake.records[0], params={"lr": 0.2}, metrics=()), *fake.records[1:]]
    again = engine.verify(tmp_path, made["id"])
    assert again["meaning"]["problems"] == [{"item": "r1", "revision": "run:r1", "reason": "differs in params, metrics"}]
    lower = report.build(state.State(tmp_path, made["id"]))
    assert lower["health"]["open"] == 1 and lower["health"]["score"] < 90
    assert "Runs that differ from the source" in report.markdown(lower)
    lost = verifier.meaning(tmp_path, {}, [("run:r1", "r1", {"id": "r1"})])
    assert lost["problems"][0]["reason"] == "the run is not stored"


def test_a_source_with_revisions_and_runs_passes_them_through(fake):
    wrapped = runs.WithRuns(fake(), "fake")
    assert wrapped.inspect(AT, plan.scope(plan.options())).platform == "fake"
    assert [r.id for r in wrapped.revisions(plan.scope(plan.options()))] == ["one", "two"]
    item = next(wrapped.files("one"))
    assert wrapped.open(item).read() == b"alpha\n"
    wrapped.close()


def test_a_long_history_resumes_in_the_middle(tmp_path, fake):
    fake.history = [revision(f"r{i}", {"n": str(i).encode(), "same": b"s"}, parents=(f"r{i - 1}",) if i else (),
                             refs=("heads/main",) if i == 11 else ()) for i in range(12)]
    identifier = approve(tmp_path, verify="none")  # verification reads everything again

    def pause_at_ten(path, content):
        if content == b"10" and state.State(tmp_path, identifier).status == "running":
            engine.pause(tmp_path, identifier)
        return content

    fake.changing = staticmethod(pause_at_ten)
    assert engine.run(tmp_path, identifier)["state"] == "paused"
    del fake.changing
    assert len(state.State(tmp_path, identifier).done_revisions()) == 11
    before = fake.opened
    assert engine.run(tmp_path, identifier)["commits"] == 12
    assert fake.opened - before < 6  # what was committed before the pause is not copied again


def test_rollback_keeps_what_another_branch_uses(tmp_path, fake):
    identifier = approve(tmp_path)
    engine.run(tmp_path, identifier)
    kept = (tmp_path / ".av" / "refs" / "heads" / "main").read_text().strip()
    (tmp_path / ".av" / "refs" / "heads" / "mine").write_text(kept)
    with state.State(tmp_path, identifier).db() as db:
        db.execute("DELETE FROM meta WHERE key IN ('record', 'moves')")
    engine.rollback(tmp_path, identifier)
    parents = json.loads((tmp_path / ".av" / "commits" / f"{kept}.json").read_text())["parents"]
    assert (tmp_path / ".av" / "commits" / f"{parents[0]}.json").is_file()


def test_estimate_and_identity():
    assert plan.identity(FileItem("a", 1), "r") == "at:r\0a"
    assert plan.identity(FileItem("a", 1, {"md5": "AB"}), "r") == "md5:ab"

    class Empty:
        def open(self, item, offset=0):
            return io.BytesIO(b"")

    assert plan.estimate(Empty(), FileItem("a", 10), 10) == {"seconds": [0, 1]}


def test_a_report_with_warnings(tmp_path, fake):
    identifier = approve(tmp_path)
    state.State(tmp_path, identifier).put("warnings", [{"message": "look here", "item": "a"}])
    assert "- look here a" in report.markdown(report.build(state.State(tmp_path, identifier)))


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_git_is_read_a_second_way(tmp_path):
    source, into = tmp_path / "git", tmp_path / "into"
    source.mkdir()
    into.mkdir()

    def git(*arguments):
        subprocess.run(["git", "-C", str(source), "-c", "user.name=A", "-c", "user.email=a@b.invalid", "-c",
                        "commit.gpgsign=false", "-c", "core.autocrlf=false", *arguments], check=True,
                       capture_output=True)

    git("init", "-b", "main")
    (source / "x.txt").write_bytes(b"hello\n")
    (source / "pointer").write_bytes(b"version https://git-lfs.github.com/spec/v1\noid sha256:00\nsize 1\n")
    git("add", ".")
    git("commit", "-m", "one")
    reader, how = verifier.second_way("git", str(source))
    head_commit = subprocess.run(["git", "-C", str(source), "rev-parse", "HEAD"], capture_output=True,
                                 text=True, check=True).stdout.strip()
    assert how == "read with git cat-file" and reader(head_commit, "x.txt").read() == b"hello\n"
    assert reader(head_commit, "pointer") is None and reader(head_commit, "nothing") is None
    assert reader(head_commit, "two\nlines") is None


def tree_of(root, ref="refs/heads/main"):
    return sorted(head(root, ref)["tree"])


def test_referenced_files_and_fetching_them_later(tmp_path, fake):
    fake.history = [revision("one", {"w.bin": b"weights", "gone": b"g"}, refs=("heads/main",)),
                    ]
    identifier = approve(tmp_path, mode="reference")
    done = engine.run(tmp_path, identifier)
    assert done["state"] == "finalised" and done["counts"]["referenced"] == 2 and done["transferred"] == 0
    assert tree_of(tmp_path) == ["gone.avref.json", "w.bin.avref.json"]
    body = json.loads((tmp_path / ".av" / "migrations" / identifier / "certificate.json").read_text())["body"]
    assert body["result"] == "complete_with_exceptions"
    record = head(tmp_path)["tree"]["w.bin.avref.json"]
    stored = next((tmp_path / ".av" / "objects").rglob(record["hash"][2:] + "*"), None)
    for name in ("w.bin", "gone"):
        (tmp_path / f"{name}.avref.json").write_text(json.dumps(
            {"migration": identifier, "revision": "one", "path": name, "location": AT}))
    assert stored is None or stored.is_file()
    result = engine.hydrate(tmp_path)
    assert result == {"fetched": ["gone", "w.bin"], "problems": [], "found": 2}
    assert (tmp_path / "w.bin").read_bytes() == b"weights" and not list(tmp_path.glob("*.avref.json"))


def test_what_cannot_be_fetched_stays_a_reference(tmp_path, fake):
    fake.history = [revision("one", {"a.remote": b"x", "b": b"2"}, refs=("heads/main",))]
    identifier = approve(tmp_path)
    assert engine.run(tmp_path, identifier)["counts"] == {"preserved": 1, "converted": 0, "partial": 0,
                                                          "referenced": 1, "unsupported": 0, "failed": 0}
    good = {"migration": identifier, "revision": "one"}
    (tmp_path / "sub").mkdir()
    for name, content in (("a.remote", {**good, "path": "a.remote", "address": "elsewhere://x"}),
                          ("b", {**good, "path": "b"}), ("no", {**good, "path": "no"}),
                          ("foreign", {"migration": "mig_00000000", "revision": "one", "path": "b"}), ("junk", [])):
        (tmp_path / "sub" / f"{name}.avref.json").write_text(json.dumps(content) if name != "junk" else "{")
    (tmp_path / "sub" / "b").write_text("mine")
    result = engine.hydrate(tmp_path, "sub")
    reasons = {p["item"].split("/")[-1].removesuffix(".avref.json"): p["reason"] for p in result["problems"]}
    assert result["fetched"] == [] and len(reasons) == 5 and "there already" in reasons["b"]
    assert "cannot be fetched" in reasons["a.remote"] and "no migration" in reasons["foreign"]
    assert (tmp_path / "sub" / "b").read_text() == "mine"
    assert engine.hydrate(tmp_path, "sub/b.avref.json")["found"] == 1
    with pytest.raises(state.MigrationError, match="outside"):
        engine.hydrate(tmp_path, "..")


def test_hybrid_copies_the_newest_and_references_the_past(tmp_path, fake):
    fake.history = [revision("one", {"same": b"s", "old": b"o", "n": b"1"}),
                    revision("two", {"same": b"s", "n": b"2"}, parents=("one",), refs=("heads/main",))]
    identifier = approve(tmp_path, mode="hybrid")
    done = engine.run(tmp_path, identifier)
    assert done["state"] == "finalised" and tree_of(tmp_path) == ["n", "same"]
    assert done["counts"]["referenced"] == 3 and done["counts"]["preserved"] == 2
    parent = head(tmp_path)["parents"][0]
    first = json.loads((tmp_path / ".av" / "commits" / f"{parent}.json").read_text())
    assert sorted(first["tree"]) == ["n.avref.json", "old.avref.json", "same.avref.json"]


def test_a_source_that_moved_is_stopped_pinned_or_taken(fake, repo):
    made = engine.make_plan(AT, "fake", plan.options())
    engine.prepare(repo, made)
    fake.history = [*fake.history, revision("three", {"a.txt": b"later\n"}, parents=("two",), refs=("heads/main",))]
    with pytest.raises(state.MigrationError, match="source changed"):
        engine.run(repo, made["id"], if_source_changed="stop")
    with pytest.raises(state.MigrationError, match="one of"):
        engine.run(repo, made["id"], if_source_changed="maybe")
    done = engine.run(repo, made["id"])
    assert done["commits"] == 2 and done["warnings"][-1]["code"] == "source-changed"
    assert head(repo, "refs/heads/main")["imported_from"]["revision"] == "two"


def test_a_source_that_lost_a_revision_or_grew_and_was_included(fake, repo):
    made = engine.make_plan(AT, "fake", plan.options())
    engine.prepare(repo, made)
    whole = fake.history
    fake.history = whole[:1]
    with pytest.raises(state.MigrationError, match="no longer holds two"):
        engine.run(repo, made["id"])
    fake.history = [*whole, revision("three", {"a.txt": b"later\n"}, parents=("two",), refs=("heads/main",))]
    done = engine.run(repo, made["id"], if_source_changed="include")
    assert done["commits"] == 3 and "newer revisions were taken" in done["warnings"][-1]["message"]


def test_what_resume_will_do(fake, repo):
    fake.history = [revision("one", {"a.txt": TOKEN}, refs=("heads/main",)),
                    revision("two", {"a.txt": b"x"}, parents=("one",), refs=("heads/main",))]
    made = engine.make_plan(AT, "fake", plan.options())
    engine.prepare(repo, made)
    engine.run(repo, made["id"])
    whats = [step["what"] for step in explain.pending(state.State(repo, made["id"]))]
    assert whats == ["repeat", "ask", "continue"]
    kept = state.State(repo, made["id"])
    kept.begin("finalise")
    kept.record("one", "broken", "failed", reason="x")
    details = " ".join(step["detail"] for step in explain.pending(kept))
    assert "move the branches" in details and "1 files that failed, the first broken" in details
    with pytest.raises(ValueError):
        kept.begin("other")


def test_personal_data_is_counted_and_old_logs_are_removed(fake, repo):
    fake.history = [revision("one", {"people.csv": b"name,email\nAda,ada@example.org\nBo,bo@example.org\n"},
                             refs=("heads/main",))]
    made = engine.make_plan(AT, "fake", plan.options())
    engine.prepare(repo, made)
    done = engine.run(repo, made["id"])
    assert done["personal"] == {"files": 1, "paths": ["people.csv"], "kinds": {
        "e-mail address": 2, "column 'email'": 1, "column 'name'": 1}}
    assert "Possible personal data" in report.markdown(done)
    folder = state.State(repo, made["id"]).folder
    assert engine.tidy(repo) == [] and (folder / "log.ndjson").is_file()
    os.utime(folder / "log.ndjson", (0, 0))
    assert [m["id"] for m in engine.history(repo)] == [made["id"]]
    assert not (folder / "log.ndjson").exists() and (folder / "report.json").is_file()


def test_an_expired_sign_in_keeps_what_was_copied_and_resume_takes_the_rest(tmp_path, fake):
    fake.broken = {"d/b.bin": AuthError("the sign-in ended")}
    identifier = approve(tmp_path)
    done = engine.run(tmp_path, identifier)
    assert done["state"] == "incomplete" and done["counts"]["failed"] == 1 and done["counts"]["preserved"] == 3
    fake.broken = {}
    assert engine.run(tmp_path, identifier)["state"] == "finalised"
    assert sorted(head(tmp_path)["tree"]) == ["a.txt", "d/b.bin"]


def test_a_full_disk_pauses_the_run_until_there_is_room(tmp_path, fake, monkeypatch):
    identifier = approve(tmp_path)

    def full(*args, **kwargs):
        raise transfer.DiskFull("no room")

    with monkeypatch.context() as patched:
        patched.setattr(transfer, "need_space", full)
        with pytest.raises(engine.MigrationError, match="What was copied is kept. Free some space"):
            engine.run(tmp_path, identifier)
    assert state.State(tmp_path, identifier).status == "paused"
    assert engine.run(tmp_path, identifier)["state"] == "finalised"


def test_a_registry_gets_the_history_the_branches_and_the_tags(tmp_path, fake):
    core._init_repo_structure(tmp_path, {"remote_url": "http://127.0.0.1:9", "project_id": "p", "project_name": "p"})
    identifier = approve(tmp_path)
    engine.run(tmp_path, identifier)
    queued = {e["commit_hash"]: e["ref_name"] for e in core.load_pending_push(tmp_path)}
    done = state.State(tmp_path, identifier).done_revisions()
    assert set(done.values()) <= set(queued)
    assert queued[done["two"]] == "p/main" and queued[done["one"]] == "p/side"
    assert [t["name"] for t in tags_sync.load_pending_tags(tmp_path)] == ["v-1"]


def test_resume_after_a_later_step_failed_leaves_newer_work_alone(tmp_path, fake, monkeypatch):
    identifier = approve(tmp_path)

    def broken(*args, **kwargs):
        raise OSError("the network went away")

    with monkeypatch.context() as patched:
        patched.setattr(proof, "certify", broken)
        with pytest.raises(OSError):
            engine.run(tmp_path, identifier)
    main = tmp_path / ".av" / "refs" / "heads" / "main"
    ours = state.State(tmp_path, identifier).done_revisions()["one"]
    main.write_text(ours, encoding="utf-8")  # someone has worked on the branch since
    assert engine.run(tmp_path, identifier)["state"] == "finalised"
    assert main.read_text(encoding="utf-8").strip() == ours


def test_a_source_that_goes_on_during_the_copy_is_still_finished(tmp_path, fake):
    identifier = approve(tmp_path)

    def later(*args):
        if len(fake.history) == 2:
            fake.history.append(revision("three", {"a.txt": b"new\n"}, parents=("two",), refs=("heads/main",)))

    done = engine.run(tmp_path, identifier, progress=later)
    assert done["state"] == "finalised" and head(tmp_path)["message"] == "say two"


def test_the_certificate_is_checked_against_the_repository(tmp_path, fake, monkeypatch):
    identifier = approve(tmp_path)
    engine.run(tmp_path, identifier)
    monkeypatch.chdir(tmp_path)
    command = ["migrate", "certificate", "verify", identifier, "--repo"]
    held = CliRunner().invoke(cli, command)
    assert held.exit_code == 0, held.output
    one = state.State(tmp_path, identifier).done_revisions()["one"]
    (tmp_path / ".av" / "commits" / f"{one}.json").unlink()
    gone = CliRunner().invoke(cli, command)
    assert gone.exit_code != 0 and f"commit {one[:12]} is missing" in gone.output


def test_the_report_counts_what_was_saved(tmp_path, fake):
    text = b"the same line again and again\n" * 500
    fake.history = [revision("one", {"a.txt": text, "keep": b"kept!"}),
                    revision("two", {"a.txt": text, "copy.txt": text, "keep": b"kept!"}, parents=("one",),
                             refs=("heads/main",))]
    fake.files = lambda self, name: (FileItem(path, len(content), {}, key="file:" + content.decode()) for path, content
                                     in next(r for r in fake.history if r["id"] == name)["files"].items())
    done = engine.run(tmp_path, approve(tmp_path))
    saved = done["savings"]
    assert saved["unchanged_bytes"] == len(text) + 5 and saved["duplicate_bytes"] >= 0
    assert "bytes unchanged between revisions" in report.markdown(done)


def test_a_run_stored_wrongly_is_never_called_complete(tmp_path, fake, monkeypatch):
    fake.history = []
    fake.records = [RunRecord("r1", experiment="exp", params={"lr": 0.1}),
                    RunRecord("r2", experiment="exp", parent="r1"), RunRecord("r3", experiment="exp", parent="gone")]
    faithful = runs._documents
    monkeypatch.setattr(runs, "_documents", lambda run: faithful(replace(run, params={})))
    made = engine.make_plan(AT, "fake", plan.options(mode="snapshot"))
    engine.prepare(tmp_path, made)
    engine.run(tmp_path, made["id"])
    body = json.loads((tmp_path / ".av" / "migrations" / made["id"] / "certificate.json").read_text())["body"]
    assert body["result"] == "complete_with_exceptions" and body["meaning"]["total"] - body["meaning"]["done"] == 2
    reasons = sorted(point["reason"] for point in body["open"])
    assert reasons == ["differs in params", "its parent run was not brought"]
    assert body["manifest"]["counts"]["links"] == 2


def test_a_full_disk_pauses_the_run_and_resume_finishes_it(tmp_path, fake, monkeypatch):
    from collections import namedtuple

    from av_integrations.core import transfer

    usage = namedtuple("usage", "total used free")
    real = transfer.shutil.disk_usage
    identifier = engine.prepare(tmp_path, engine.make_plan(AT, "fake", plan.options())).id
    monkeypatch.setattr(transfer.shutil, "disk_usage", lambda folder: usage(1, 1, 0))
    with pytest.raises(state.MigrationError, match="are needed .* What was copied is kept"):
        engine.run(tmp_path, identifier)
    kept = state.State(tmp_path, identifier)
    assert kept.status == "paused" and not kept.done_revisions()
    monkeypatch.setattr(transfer.shutil, "disk_usage", real)
    done = engine.run(tmp_path, identifier)
    assert done["state"] == "finalised" and done["counts"]["preserved"] == 4 and done["counts"]["failed"] == 0


@pytest.mark.parametrize("written, kept", [
    ("2024-05-12", "2024-05-12T00:00:00+00:00"), ("2024-05-12T10:00:00", "2024-05-12T10:00:00+00:00"),
    ("2024-05-12T10:00:00Z", "2024-05-12T10:00:00+00:00"), ("2024-05", "1970-01-01T00:00:00+00:00"),
    ("spring", "1970-01-01T00:00:00+00:00"), ("", "1970-01-01T00:00:00+00:00")])
def test_a_time_without_a_zone_or_a_clock_still_migrates(tmp_path, fake, written, kept):
    fake.history = [revision("one", {"a.txt": b"a"}, refs=("heads/main",), time=written)]
    made = engine.make_plan(AT, "fake", plan.options())
    engine.prepare(tmp_path, made)
    assert engine.run(tmp_path, made["id"])["state"] == "finalised"
    commit = head(tmp_path)
    assert commit["timestamp"] == kept and commit["imported_from"]["time"] == written


@pytest.mark.parametrize("verify", ["full", "none"])
def test_a_run_file_that_can_only_be_referenced_stays_a_reference(tmp_path, fake, verify):
    fake.history = []
    fake.records = [RunRecord("r1", experiment="exp",
                              artifacts=(FileItem("model.bin", 0, reference="ftp://elsewhere/model.bin"),))]
    made = engine.make_plan(AT, "fake", plan.options(mode="snapshot", verify=verify))
    engine.prepare(tmp_path, made)
    done = engine.run(tmp_path, made["id"])
    assert done["state"] == "finalised" and done["counts"]["referenced"] == 1, done["counts"]
    tree = head(tmp_path, "refs/heads/imported-fake-exp")["tree"]
    assert not any(path.endswith("/model.bin") for path in tree) or tree["runs/r1/artifacts/model.bin"]["size"] > 0
