"""The store's builder and the checks a submission goes through."""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest
from av_integrations.plugins import PluginRefused, trust

from plugin_wheels import Store, manifest, wheel

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import build_store  # noqa: E402
import store_submit  # noqa: E402

BODY = """### Package name on PyPI

av-plugin-example

### Version

0.1.0

### Repository

https://github.com/someone/av-plugin-example

### Licence

Apache-2.0

### What it does

Reads a folder.

### Contact

someone

### Confirmations

- [X] a
- [X] b
- [X] c
"""


def entry(**changes) -> dict:
    data = {"id": "my-plugin", "name": "Mine", "description": "d", "label": "public", "kind": "source", "publisher": "p",
            "license": "MIT", "repository": "https://github.com/a/b", "status": "active", "added": "2026-12-29",
            "versions": [{"version": "1.0", "sdk": ">=1", "permissions": {},
                          "files": [{"name": "a-1.0-py3-none-any.whl", "url": "https://x/a.whl", "sha256": "0" * 64}]}]}
    data.update(changes)
    return data


def folder(tmp_path, *entries, admins=()) -> Path:
    (tmp_path / "plugins").mkdir(parents=True, exist_ok=True)
    (tmp_path / "admin.json").write_text(json.dumps({"ids": list(admins)}))
    for item in entries:
        (tmp_path / "plugins" / f"{item.get('id', 'x')}.json").write_text(json.dumps(item))
    return tmp_path


def test_the_shipped_store_is_clean(capsys):
    assert build_store.main(["--check"]) == 0
    assert "no problems" in capsys.readouterr().out


@pytest.mark.parametrize("changes, says", [
    ({"label": "admin"}, "admin.json"), ({"label": "gold"}, "admin or public"), ({"kind": "x"}, "kind is"),
    ({"status": "gone"}, "status is"), ({"status": "blocked"}, "needs a reason"), ({"included": True}, "included"),
    ({"versions": []}, "no versions"), ({"publisher": ""}, "missing publisher"), ({"id": "git"}, "AV's own"),
    ({"versions": [5]}, "a version is an object"), ({"versions": [{"version": "x", "permissions": {"root": 1}}]}, "root"),
    ({"versions": [{"version": "1", "sdk": "1", "files": [{"name": "../a.whl", "url": "http://x", "sha256": "1"}]}]},
     "wheel file name"),
    ({"repository": "javascript:alert(1)"}, "must start with https"),
])
def test_what_an_entry_may_not_do(tmp_path, capsys, changes, says):
    assert build_store.main(["--store", str(folder(tmp_path, entry(**changes))), "--check"]) == 1
    assert says in capsys.readouterr().err


def test_broken_files(tmp_path, capsys):
    store = folder(tmp_path)
    (store / "plugins" / "bad.json").write_text("[1]")
    (store / "plugins" / "other.json").write_text(json.dumps(entry()))
    assert build_store.main(["--store", str(store), "--check"]) == 1
    assert "an entry is an object" in capsys.readouterr().err
    assert build_store.main(["--store", str(tmp_path / "none"), "--check"]) == 1


def test_building_signs_with_the_shipped_key_or_says_it_did_not(tmp_path, monkeypatch, capsys):
    store = folder(tmp_path / "store", entry(label="admin"), admins=["my-plugin"])
    out = tmp_path / "site"
    monkeypatch.delenv("AV_STORE_SIGNING_KEY", raising=False)
    assert build_store.main(["--store", str(store), "--out", str(out), "--serial", "7"]) == 0
    assert "unsigned preview" in capsys.readouterr().out and not (out / "store" / "index.sig").exists()
    keys = Store(tmp_path / "keys")
    monkeypatch.setenv("AV_STORE_SIGNING_KEY", keys.private.decode())
    monkeypatch.setenv("AV_STORE_KEY_FILE", str(keys.key_file))
    assert build_store.main(["--store", str(store), "--out", str(out)]) == 0
    index = trust.open_index((out / "store" / "index.json").read_bytes(), (out / "store" / "index.sig").read_text())
    ids = [p["id"] for p in index["plugins"]]
    assert "my-plugin" in ids and "git" in ids


def test_keygen_never_overwrites(tmp_path, monkeypatch):
    monkeypatch.setattr(trust, "KEY_PATH", tmp_path / "pub")
    key = tmp_path / "private" / "store.key"
    assert build_store.main(["--keygen", "--key-file", str(key)]) == 0
    assert len((tmp_path / "pub").read_text().strip()) == 64
    assert build_store.main(["--keygen", "--key-file", str(key)]) == 1


def test_the_form_is_read_as_data():
    answers, problems = store_submit.parse(BODY)
    assert problems == [] and answers["package"] == "av-plugin-example"
    bad = BODY.replace("av-plugin-example\n\n### Version", "x; rm -rf /\n\n### Version").replace("- [X] c", "- [ ] c")
    bad = bad.replace("Reads a folder.", "d" * 201).replace("https://github.com/someone/av-plugin-example", "file:///etc")
    problems = store_submit.parse(bad)[1]
    assert len(problems) == 4
    assert "`Version` is missing" in store_submit.parse("")[1]


def test_the_entry_comes_from_the_package(tmp_path):
    path = wheel(tmp_path)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()

    def lookup(name, version, sha=digest):
        return {path.name: {"url": f"https://files.example/{path.name}", "digests": {"sha256": sha}}}

    answers = store_submit.parse(BODY)[0]
    real = store_submit.entry_for

    def entry_for(answers, wheels, lookup):
        return real(answers, wheels, lookup, lambda *file: None)

    made = entry_for(answers, [path], lookup)
    assert made["versions"][0]["attested"] is False
    assert made["id"] == "example-folder" and made["label"] == "public"
    assert build_store.check(folder(tmp_path / "s", made), set())[1] == []
    for change, says in (({"version": "9"}, "version"), ({"license": "MIT"}, "licence"), ({"package": "nope"}, "no wheel")):
        with pytest.raises(PluginRefused, match=says):
            entry_for({**answers, **change}, [path], lookup)
    with pytest.raises(PluginRefused, match="not the file PyPI lists"):
        entry_for(answers, [path], lambda n, v: lookup(n, v, "0" * 64))
    native = tmp_path / "other-1-cp312-cp312-linux_x86_64.whl"
    native.write_bytes(b"x")
    with pytest.raises(PluginRefused, match="pure Python"):
        entry_for(answers, [native], lookup)
    newer = json.loads(json.dumps(made))
    newer["versions"][0]["version"] = "0.2.0"
    assert [v["version"] for v in store_submit.merged(made, newer)["versions"]] == ["0.1.0", "0.2.0"]
    for old, new, says in ((made, made, "already listed"), ({**made, "status": "blocked"}, newer, "blocked"),
                           ({**made, "repository": "x"}, newer, "listed from")):
        with pytest.raises(PluginRefused, match=says):
            store_submit.merged(old, new)


def test_a_submission_end_to_end(tmp_path, monkeypatch):
    path = wheel(tmp_path, manifest(id="example-folder"))
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    monkeypatch.setattr(store_submit, "download", lambda package, version, into: [path])
    monkeypatch.setattr(store_submit, "published",
                        lambda name, version: {path.name: {"url": "https://x/" + path.name, "digests": {"sha256": digest}}})
    real = store_submit.entry_for
    monkeypatch.setattr(store_submit, "entry_for", lambda answers, wheels: real(answers, wheels, store_submit.published, lambda *file: None))
    body = tmp_path / "body.md"
    body.write_text(BODY, encoding="utf-8")
    store = folder(tmp_path / "store")
    args = ["--issue", str(body), "--work", str(tmp_path / "work"), "--store", str(store)]
    assert store_submit.main(args) == 0
    made = (tmp_path / "work" / "entry.json").read_text()
    (store / "plugins" / "example-folder.json").write_text(made)
    assert store_submit.main(args) == 1 and "already listed" in (tmp_path / "work" / "report.md").read_text()
    body.write_text("nothing")
    assert store_submit.main(args) == 1


def test_an_attestation_counts_only_from_the_named_repository():
    record = {"attestation_bundles": [{"publisher": {"kind": "GitHub", "repository": "Some/One", "workflow": "r.yml"}}]}
    assert store_submit.attested(record, "https://github.com/some/one.git")
    assert not store_submit.attested(record, "https://github.com/some/two")
    assert not store_submit.attested(record, "https://gitlab.com/some/one")
    assert not store_submit.attested(None, "https://github.com/some/one")
    assert not store_submit.attested({"attestation_bundles": [{}]}, "https://codeberg.org/a/b")


def test_the_provenance_request(monkeypatch):
    import io
    import urllib.error

    def answer(code):
        def open_(request, timeout):
            assert request.full_url == "https://pypi.org/integrity/p/1.0/p.whl/provenance"
            assert request.get_header("Accept") == "application/vnd.pypi.integrity.v1+json"
            if code == 200:
                return io.BytesIO(b'{"attestation_bundles": []}')
            raise urllib.error.HTTPError(request.full_url, code, "no", {}, None)
        monkeypatch.setattr(store_submit.urllib.request, "urlopen", open_)

    answer(200)
    assert store_submit.provenance("p", "1.0", "p.whl") == {"attestation_bundles": []}
    answer(404)
    assert store_submit.provenance("p", "1.0", "p.whl") is None
    answer(403)
    with pytest.raises(urllib.error.HTTPError):
        store_submit.provenance("p", "1.0", "p.whl")


def test_a_rebuild_is_compared_by_contents(tmp_path, capsys):
    import zipfile

    import store_rebuild

    def made(name, body, record):
        path = tmp_path / name
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("p/__init__.py", body)
            archive.writestr("p-1.dist-info/RECORD", record)
            archive.writestr("p-1.dist-info/WHEEL", record)
        return str(path)

    assert store_rebuild.main([made("a.whl", "x = 1", "one"), made("b.whl", "x = 1", "two")]) == 0
    assert store_rebuild.main([made("a.whl", "x = 1", "one"), made("c.whl", "x = 2", "one")]) == 1
    assert "differs: p/__init__.py" in capsys.readouterr().out


def test_the_flags_of_a_version_are_checked(tmp_path):
    item = entry()
    item["versions"][0]["rebuilt"] = "yes"
    _, problems = build_store.check(folder(tmp_path, item), set())
    assert "rebuilt is true or false" in problems[0]


def test_the_weekly_check_pins_the_newest_files_of_listed_plugins(tmp_path):
    import store_audit

    assert store_audit.pins(tmp_path) == []
    (tmp_path / "plugins").mkdir()
    wheel = lambda name: {"name": name}  # noqa: E731
    (tmp_path / "plugins" / "a.json").write_text(json.dumps({"status": "active", "versions": [
        {"files": [wheel("old-1.0-py3-none-any.whl")]},
        {"files": [wheel("a_plugin-2.0-py3-none-any.whl"), wheel("aether_vault_plugin_sdk-1.0.0-py3-none-any.whl"),
                   wheel("requests-2.33.0-py3-none-any.whl")]}]}), encoding="utf-8")
    (tmp_path / "plugins" / "b.json").write_text(json.dumps({"status": "blocked", "versions": [
        {"files": [wheel("b-1.0-py3-none-any.whl")]}]}), encoding="utf-8")
    assert store_audit.main(["--store", str(tmp_path), "--out", str(tmp_path / "pins.txt")]) == 0
    assert (tmp_path / "pins.txt").read_text(encoding="utf-8") == "a_plugin==2.0\nrequests==2.33.0\n"
