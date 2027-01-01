"""An offline package: made from a source, checked, and imported without it."""
from __future__ import annotations

import json
import shutil
import sys
import zipfile
from pathlib import Path

import pytest
from click.testing import CliRunner

from av_core import sealing as backup_security
from av_engine import machine
from av_cli.main import cli
from av_integrations import adapters
from av_integrations.adapters.package import PackageSource, parts
from av_integrations.migration import engine, package, plan, state
from av_plugin_sdk.errors import Damaged, NotFound, Unsupported
from av_plugin_sdk.types import FileItem, MetricPoint, MetricSeries, RunRecord, Scope

sys.path.append(str(Path(__file__).parent))
import test_engine  # noqa: E402
from fake_source import revision  # noqa: E402

AT, fake = test_engine.AT, test_engine.fake


def made_from(fake, tmp_path, name="p.avpkg", **kwargs) -> Path:
    target = tmp_path / name
    package.write(engine.make_plan(AT, "fake", plan.options()), target, **kwargs)
    return target


def bring_in(target: Path, tmp_path: Path, into: str = "into") -> dict:
    folder = tmp_path / into
    folder.mkdir()
    made = engine.make_plan(str(target), "package", plan.options())
    engine.prepare(folder, made)
    return engine.run(folder, made["id"]) | {"root": folder, "plan": made}


def test_a_package_holds_history_and_runs_and_imports_without_the_source(fake, tmp_path, monkeypatch):
    monkeypatch.setenv("AV_AUTHOR", "Ada")
    model = FileItem("model.bin", 5, {}, key="file:model")
    fake.records = [RunRecord("r1", "one", "exp", "finished", "", "", {"lr": 0.1}, {},
                              (MetricSeries("loss", (MetricPoint(1, 0.5),)),), (model,))]
    target = made_from(fake, tmp_path)
    monkeypatch.delitem(adapters.SOURCES, "fake")  # nothing of the source is needed any more
    assert adapters.create("package").detect(str(target)).platform == "package"
    done = bring_in(target, tmp_path)
    assert done["state"] == "finalised" and done["meaning"]["problems"] == []
    assert done["commits"] == 3 and done["plan"]["warnings"][0]["code"] == "package"
    assert engine.verify(done["root"], done["plan"]["id"])["problems"] == []
    head = test_engine.head(done["root"])
    assert head["imported_from"]["extra"]["packaged_from"] == "fake"
    found = engine.make_plan(str(target))
    assert found["adapter"]["name"] == "package"


def test_encrypted_and_split_packages(fake, tmp_path, monkeypatch):
    monkeypatch.setenv("AV_AUTHOR", "Ada")
    with pytest.raises(state.MigrationError, match="AV_BACKUP_PASSPHRASE"):
        made_from(fake, tmp_path, encrypt=True)
    monkeypatch.setenv("AV_BACKUP_PASSPHRASE", "a long passphrase")
    target = made_from(fake, tmp_path, "s.avpkg", encrypt=True)
    assert target.read_bytes().startswith(backup_security.MAGIC)
    assert bring_in(target, tmp_path, "one")["state"] == "finalised"
    monkeypatch.setattr(machine, "filesystem_type", lambda path: "FAT32")
    monkeypatch.setattr(machine, "FAT32_MAX_FILE", 200)
    split = made_from(fake, tmp_path, "big.avpkg")
    assert not split.exists() and (tmp_path / "big.avpkg.001").stat().st_size == 200
    assert len(parts(tmp_path / "big.avpkg.001")) > 1
    assert bring_in(tmp_path / "big.avpkg.001", tmp_path, "two")["state"] == "finalised"
    with pytest.raises(state.MigrationError, match="never overwrites"):
        made_from(fake, tmp_path, "big.avpkg")
    monkeypatch.delenv("AV_BACKUP_PASSPHRASE")
    with pytest.raises(Unsupported, match="AV_BACKUP_PASSPHRASE"):
        adapters.create("package").inspect(str(target), Scope())


def test_a_changed_or_missing_package_is_refused(fake, tmp_path):
    target = made_from(fake, tmp_path)
    with zipfile.ZipFile(target) as archive:
        entries = {name: archive.read(name) for name in archive.namelist()}

    def rewritten(change) -> Path:
        out = tmp_path / "changed.avpkg"
        changed = dict(entries)
        change(changed)
        with zipfile.ZipFile(out, "w") as archive:
            for name, data in changed.items():
                archive.writestr(name, data)
        return out

    def edit_index(changed) -> None:
        document = json.loads(changed["package.json"])
        document["location"] = "elsewhere"
        changed["package.json"] = json.dumps(document).encode()

    with pytest.raises(Damaged, match="signature"):
        adapters.create("package").inspect(str(rewritten(edit_index)), Scope())
    source = adapters.create("package")
    body = rewritten(lambda c: c.update({n: b"other" for n in c if n.startswith("files/")}))
    source.inspect(str(body), Scope())
    item = next(source.files("one"))
    with pytest.raises(Damaged, match="differs from what was signed"):
        source.open(item)
    source.close()
    gone = rewritten(lambda c: [c.pop(n) for n in list(c) if n.startswith("files/")])
    source = adapters.create("package")
    source.inspect(str(gone), Scope())
    with pytest.raises(Damaged, match="lacks or damages"):
        source.open(next(source.files("one")))
    with pytest.raises(Unsupported, match="only referenced"):
        source.open(FileItem("x", 1, reference="http://x"))
    source.close()
    (tmp_path / "junk.avpkg").write_bytes(b"PK\x05\x06" + bytes(18))
    with pytest.raises(Damaged, match="not a readable"):
        adapters.create("package").inspect(str(tmp_path / "junk.avpkg"), Scope())
    with pytest.raises(NotFound):
        adapters.create("package").inspect(str(tmp_path / "no.avpkg"), Scope())
    assert PackageSource().detect(str(tmp_path / "no.avpkg")) is None
    (tmp_path / "text").write_text("hello")
    assert adapters.create("package").detect(str(tmp_path / "text")) is None


def test_the_command_writes_and_reads_a_package(fake, tmp_path, monkeypatch):
    monkeypatch.setenv("AV_AUTHOR", "Ada")
    monkeypatch.chdir(tmp_path)
    fake.history = [revision("one", {"a.txt": b"alpha\n"}, refs=("heads/main",))]
    out = CliRunner().invoke(cli, ["migrate", "from", "fake", AT, "--package", "x.avpkg"], catch_exceptions=False)
    assert out.exit_code == 0 and "signed with" in out.output and (tmp_path / "x.avpkg").is_file()
    (tmp_path / "into").mkdir()
    monkeypatch.chdir(tmp_path / "into")
    done = CliRunner().invoke(cli, ["migrate", "from", "package", "../x.avpkg", "--yes"], catch_exceptions=False)
    assert done.exit_code == 0, done.output
    bad = CliRunner().invoke(cli, ["migrate", "from", "fake", AT, "--encrypt"], catch_exceptions=False)
    assert bad.exit_code == 2
    again = CliRunner().invoke(cli, ["migrate", "from", "fake", AT, "--package", "../x.avpkg"], catch_exceptions=False)
    assert again.exit_code != 0 and "never overwrites" in again.output
    shutil.rmtree(tmp_path / "into", ignore_errors=True)


def test_what_the_writer_refuses_or_only_notes(fake, tmp_path, monkeypatch):
    fake.history = [revision("one", {"a.txt": b"alpha\n", "far.remote": b"http://elsewhere/x"}, refs=("heads/main",))]
    target = made_from(fake, tmp_path)
    source = adapters.create("package")
    source.inspect(str(target), Scope())
    assert [i.reference != "" for i in source.files("one")] == [False, True]
    source.close()
    source.close()
    fake.hashed = True
    monkeypatch.setattr(fake, "changing", staticmethod(lambda path, content: content + b"!"), raising=False)
    with pytest.raises(Damaged, match="differs from the hash"):
        made_from(fake, tmp_path, "h.avpkg")
    monkeypatch.setattr(fake, "changing", None, raising=False)
    monkeypatch.setattr(package.casobj, "sign_object", lambda body, folder: None)
    with pytest.raises(state.MigrationError, match="is signed"):
        made_from(fake, tmp_path, "n.avpkg")


def test_a_hash_that_is_a_path_is_refused_before_any_file_is_read(tmp_path):

    (tmp_path / "private").write_bytes(b"not part of any package")
    source = PackageSource()
    for digest in (str(tmp_path / "private"), "../private", "A" * 64, ""):
        with pytest.raises(Damaged, match="no usable SHA-256"):
            source.open(FileItem("a.txt", 1, {"sha256": digest}))


@pytest.mark.parametrize("rule", ["", "exclude", "redact", "import"])
def test_a_secret_is_dealt_with_before_it_is_packed(fake, tmp_path, monkeypatch, rule):
    monkeypatch.setenv("AV_AUTHOR", "Ada")
    secret = b'token = "' + b"ghp_" + b"0123456789abcdefghijABCDEFGHIJ456789" + b'"\n'
    fake.history = [revision("one", {"creds.py": secret, "a.txt": b"a\n"}, refs=("heads/main",))]
    fake.records = [RunRecord("r1", "one", "exp", "finished", "", "", {"password": "hunter2hunter2"}, {}, (), ())]
    target = tmp_path / "p.avpkg"
    made = package.write(engine.make_plan(AT, "fake", plan.options()), target, on_secret=rule)
    if not rule:
        assert not target.exists() and {f["path"] for f in made["secrets"]} == {"creds.py", "run r1"}
        return
    with zipfile.ZipFile(target) as archive:
        held = b"".join(archive.read(name) for name in archive.namelist())
    assert (b"ghp_0123" in held) == (rule == "import") and (b"hunter2" in held) == (rule == "import")
    assert made["left_out"] == (["creds.py", "run r1"] if rule == "exclude" else [])
    assert bring_in(target, tmp_path)["state"] in ("finalised", "paused")


def test_the_command_asks_about_secrets_or_stops(fake, tmp_path, monkeypatch):
    fake.history = [revision("one", {"c.py": b'password = "' + b"q" * 12 + b'"\n'}, refs=("heads/main",))]
    monkeypatch.chdir(tmp_path)
    args = ["migrate", "from", "fake", AT, "--package", "p.avpkg"]
    stopped = CliRunner().invoke(cli, ["--output", "json", *args])
    assert stopped.exit_code == 30 and not (tmp_path / "p.avpkg").exists()
    command = cli.commands["migrate"].commands["from"]
    monkeypatch.setitem(command.callback.__globals__, "_at_terminal", lambda: True)
    assert CliRunner().invoke(cli, args, input="stop\n").exit_code == 30
    assert CliRunner().invoke(cli, args, input="exclude\n").exit_code == 0 and (tmp_path / "p.avpkg").exists()
