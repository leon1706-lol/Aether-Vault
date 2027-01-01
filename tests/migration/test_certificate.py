"""The certificate: what it says follows from the numbers, any change is seen, names can be hidden."""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from python.av_engine import fsutil
from python.av_cli.main import cli
from python.av_integrations.migration import certificate as made
from python.av_integrations.migration.manifest import Manifest

checker = made.checker


@pytest.fixture(autouse=True)
def own_user_folder(tmp_path_factory, monkeypatch):
    folder = tmp_path_factory.mktemp("user")
    monkeypatch.setattr(fsutil, "USER_CONFIG_DIR", folder)
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    return folder


def manifest(order=(0, 1, 2)) -> Manifest:
    built = Manifest()
    rows = [{"path": f"f{i}", "sha256": str(i) * 64} for i in range(3)]
    built.extend("files", [rows[i] for i in order])
    built.add("revisions", {"id": "r1", "commit": "c1"})
    return built


def facts(**changes) -> dict:
    base = {"state": "finalised", "source": {"platform": "git", "address": "/home/ada/secret-project"},
            "target": {"project": "lab-of-ada", "commits": ["a" * 64], "refs": {"refs/heads/main": "a" * 64}},
            "plan_hash": "p" * 64, "options": {"verify": "full"}, "versions": {"av": "1.16.0"},
            "times": {"finished": "2026-12-29T10:00:00Z"}, "approvals": ["ada@example.org"],
            "conversions": {"pickle": {"count": 0, "rule": 1}}, "hash_methods": ["sha256"], "checked_how": "git fsck",
            "open": [], "exceptions": [], "transfer": {"done": 3, "total": 3},
            "verification": {"done": 3, "total": 3}, "meaning": {"done": 3, "total": 3}}
    return {**base, **changes}


def certificate(**changes) -> dict:
    return made.build(facts(**changes), manifest(), signer="Ada")


def test_the_manifest_root_ignores_order_and_sees_every_change():
    one, two = manifest(), manifest((2, 0, 1))
    assert one.plain_root() == two.plain_root()
    assert one.roots(salted=True) != two.roots(salted=True)
    assert Manifest.from_record(one.record()).roots(salted=True) == one.roots(salted=True)
    assert one.record()["plain_root"] == one.plain_root()
    changed = manifest()
    changed.add("links", {"from": "a", "to": "b"})
    assert changed.plain_root() != one.plain_root() and changed.counts()["links"] == 1
    assert Manifest().roots(salted=False)["files"] == Manifest().roots(salted=False)["links"]


def test_both_documents_follow_their_published_schemas():
    jsonschema = pytest.importorskip("jsonschema")
    schemas = Path(made.__file__).resolve().parents[2] / "av_cli" / "schemas"
    for name, document in (("certificate", made.withdraw(certificate(open=[{"reason": "x"}]), "2026-12-30")),
                           ("manifest", manifest().record())):
        schema = json.loads((schemas / f"migration-{name}-1.0.schema.json").read_text(encoding="utf-8"))
        jsonschema.validate(document, schema)


def test_a_clean_migration_is_complete_and_checks():
    document = certificate()
    assert checker.check(document) == []
    assert document["body"]["result"] == "complete"
    fingerprint = document["body"]["signer"]["fingerprint"]
    assert checker.check(document, key=fingerprint) == []
    assert checker.check(document, key="0000:0000:0000:0000") == ["not signed with the expected key"]
    assert "secret-project" not in json.dumps(document["body"])
    assert made.shown(document, document["body"]["source"]["address"]) == "/home/ada/secret-project"


@pytest.mark.parametrize("changes", [
    {"exceptions": [{"reason": "left out: a secret", "item": "conf/.env"}]},
    {"open": [{"reason": "a link to the old server"}]},
    {"transfer": {"done": 2, "total": 3}}, {"verification": {"done": 0, "total": 3}}])
def test_anything_left_over_is_never_complete(changes):
    document = certificate(**changes)
    assert document["body"]["result"] == "complete_with_exceptions" and checker.check(document) == []


@pytest.mark.parametrize("state", ["planned", "running", "paused", "incomplete", "cancelled", "rolled_back"])
def test_unfinished_migrations_get_none(state):
    with pytest.raises(ValueError):
        certificate(state=state)


def test_every_change_is_noticed():
    document = certificate(exceptions=[{"reason": "left out", "item": "x"}])
    body = document["body"]
    for field in body:
        broken = copy.deepcopy(document)
        broken["body"][field] = "something else"
        assert checker.check(broken), field
    other = certificate()
    assert checker.check({**document, "signature": other["signature"]})
    renamed = copy.deepcopy(document)
    renamed["names"]["#1"]["value"] = "/another/place"
    assert checker.check(renamed) == ["the name #1 is not the one that was signed"]
    assert checker.check({**document, "certificate_version": 2}) == ["not a certificate of version 1"]
    assert checker.check([]) == ["not a certificate of version 1"]
    assert checker.check({**document, "body": None}) == ["the certificate is incomplete"]
    for signature, said in (({"algo": "rsa"}, "unknown signature algorithm: rsa"), ({}, "the signature is damaged")):
        assert checker.check({**document, "signature": signature}) == [said]


def test_a_signed_lie_is_still_refused(own_user_folder):
    keys = made.key_folder()
    body = copy.deepcopy(certificate(open=[{"reason": "x"}])["body"])
    body["result"] = "complete"
    assert checker.check(made._signed(body, {}, keys)) == [
        "the result says complete but the numbers give complete_with_exceptions"]
    del body["open"]
    assert checker.check(made._signed(body, {}, keys)) == ["the certificate is incomplete"]
    body["signer"]["fingerprint"] = "0000:0000:0000:0000"
    assert checker.check(made._signed(body, {}, keys)) == ["signed with another key than the certificate names"]


def test_hidden_names_still_verify_and_withdrawal_shows():
    document = certificate(exceptions=[{"reason": "left out", "item": "people/ada.csv"}])
    hidden = made.hide_names(document)
    assert checker.check(hidden) == [] and hidden["body"] == document["body"]
    text = json.dumps(hidden)
    for name in ("ada.csv", "secret-project", "ada@example.org", "lab-of-ada", manifest().plain_root()):
        assert name not in text
    assert "(hidden) left out" in made.page(hidden) and "people/ada.csv left out" in made.page(document)
    gone = made.withdraw(document, "2026-12-30T00:00:00Z")
    assert checker.check(gone) == ["withdrawn: the migration it describes was undone"]
    assert "Withdrawn" in made.page(gone) and made.WORDING.split(".")[0] in made.page(document)
    assert "<strong>Complete</strong>" in made.page(certificate())


def test_no_signature_without_the_crypto_library(monkeypatch):
    keys = made.key_folder()
    monkeypatch.setattr(made.casobj, "sign_object", lambda _doc, _root: None)
    with pytest.raises(made.signing.SigningUnavailable):
        made.build(facts(), manifest(), signer="Ada", keys=keys)


def test_without_cryptography_the_checker_says_so(monkeypatch):
    document = certificate()
    monkeypatch.setitem(__import__("sys").modules, "cryptography.exceptions", None)
    assert "install the `certificate` extra" in checker.check(document)[0]


def test_the_standalone_checker(tmp_path, capsys):
    path = tmp_path / "c.avcert.json"
    path.write_text(json.dumps(certificate()), encoding="utf-8")
    assert checker.main([str(path)]) == 0 and "complete" in capsys.readouterr().out
    assert checker.main([str(path), "--key", "nope"]) == 1
    assert checker.main([str(tmp_path / "none")]) == 2


def av(*args):
    result = CliRunner().invoke(cli, ["--output", "json", "migrate", "certificate", *args])
    return result, json.loads(result.output.strip().splitlines()[-1])


def plain(*args):
    result = CliRunner().invoke(cli, ["migrate", "certificate", *args])
    return result.exit_code, result.output


def test_commands(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    (repo / ".av" / "commits").mkdir(parents=True)
    (repo / ".av" / "refs" / "heads").mkdir(parents=True)
    folder = repo / ".av" / "migrations" / "mig_00000001"
    folder.mkdir(parents=True)
    document = certificate(exceptions=[{"reason": "left out", "item": "conf/.env"}])
    (folder / "certificate.json").write_text(json.dumps(document), encoding="utf-8")
    monkeypatch.chdir(repo)

    result, out = av("show", "mig_00000001")
    assert result.exit_code == 0 and out["data"]["body"]["result"] == "complete_with_exceptions"
    assert "conf/.env left out" in plain("show", "mig_00000001")[1]

    result, out = av("verify", "mig_00000001")
    assert result.exit_code == 0 and out["data"]["unchanged"]
    result, out = av("verify", "mig_00000001", "--repo")
    assert result.exit_code == 26 and len(out["error"]["data"]["missing"]) == 2
    (repo / ".av" / "commits" / ("a" * 64 + ".json")).write_text("{}")
    (repo / ".av" / "refs" / "heads" / "main").write_text("b" * 64)
    assert "has moved to bbbbbbbbbbbb" in av("verify", "mig_00000001", "--repo")[1]["error"]["message"]
    (repo / ".av" / "refs" / "heads" / "main").write_text("a" * 64)
    code, text = plain("verify", "mig_00000001", "--repo")
    assert code == 0 and "holds everything" in text

    shared = tmp_path / "shared.json"
    assert av("export", "mig_00000001", str(shared), "--hide-names")[0].exit_code == 0
    assert "conf/.env" not in shared.read_text(encoding="utf-8")
    assert plain("verify", str(shared))[0] == 0
    assert av("export", "mig_00000001", str(shared))[0].exit_code != 0
    code, text = plain("export", "mig_00000001", str(shared), "--html", "--overwrite")
    assert code == 0 and shared.read_text(encoding="utf-8").startswith("<!doctype html>")

    assert av("show", "mig_missing")[0].exit_code != 0
    (tmp_path / "bad.json").write_text("[]")
    assert av("show", str(tmp_path / "bad.json"))[0].exit_code != 0
    changed = copy.deepcopy(document)
    changed["body"]["result"] = "complete"
    (tmp_path / "bad.json").write_text(json.dumps(changed))
    assert av("verify", str(tmp_path / "bad.json"))[0].exit_code == 26


def test_verify_reads_the_source_again(tmp_path, monkeypatch):
    project = tmp_path / "project"
    project.mkdir()
    (project / "a.txt").write_bytes(b"one\n")
    monkeypatch.chdir(tmp_path)
    runner = CliRunner()
    moved = tmp_path / "moved"
    assert runner.invoke(cli, ["migrate", str(project), "--into", str(moved), "--yes"]).exit_code == 0
    monkeypatch.chdir(moved)
    file, = (moved / ".av" / "migrations").glob("*/certificate.json")
    result, out = av("verify", str(file), "--against-source")
    assert result.exit_code == 0 and out["data"]["source"]["source_unchanged"]
    assert plain("verify", str(file), "--against-source")[0] == 0

    (project / "a.txt").write_bytes(b"changed\n")
    result, out = av("verify", str(file), "--against-source")
    assert result.exit_code == 26 and "source" in out["error"]["message"]

    (project / "a.txt").unlink()
    project.rmdir()
    assert av("verify", str(file), "--against-source")[0].exit_code == 15
    monkeypatch.chdir(tmp_path)
    (tmp_path / "other" / ".av").mkdir(parents=True)
    monkeypatch.chdir(tmp_path / "other")
    result, out = av("verify", str(file), "--against-source")
    assert result.exit_code == 15 and "no migration" in out["error"]["message"]


def test_a_certificate_file_that_is_not_there_says_so(tmp_path, monkeypatch):
    from click.testing import CliRunner

    from av_cli.main import cli

    monkeypatch.chdir(tmp_path)
    found = CliRunner().invoke(cli, ["migrate", "certificate", "verify", "gone.avcert.json"])
    assert found.exit_code == 15 and "there is no file gone.avcert.json" in found.output
