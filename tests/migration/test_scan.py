"""`av migrate scan`: what on this computer could move, without changing anything."""
from __future__ import annotations

import json
import sys
from pathlib import Path

from av_integrations.migration import scan

sys.path.append(str(Path(__file__).parent))
import test_export  # noqa: E402

av, git, no_real_registry = test_export.av, test_export.git, test_export.no_real_registry
pytestmark = test_export.pytestmark


def write(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)


def test_the_usual_places_and_named_folders_are_listed(tmp_path, monkeypatch):
    home = tmp_path / "home"
    write(home / "models" / "blobs" / "sha256-aa", b"x" * 100)
    write(home / "models" / "manifests" / "registry.ollama.ai" / "library" / "m" / "latest", b"{}")
    monkeypatch.setenv("OLLAMA_MODELS", str(home / "models"))
    monkeypatch.setattr(scan.Path, "home", lambda: home)
    work = tmp_path / "my work"
    repo = work / "vision"
    repo.mkdir(parents=True)
    git(repo, "init", "-q")
    (repo / ".av").mkdir()
    write(work / "node_modules" / "x.txt", b"x")
    write(work / "notes" / "a.txt", b"a")
    rows = json.loads(av("--output", "json", "migrate", "scan", str(work)))["data"]["found"]
    by_source = {r["source"]: r for r in rows}
    assert set(by_source) == {"git", "ollama"}
    assert by_source["git"]["in_av"] and by_source["git"]["command"] == f'av migrate from git "{repo}"'
    assert by_source["ollama"]["bytes"] == 102 and not by_source["ollama"]["at_least"]
    text = av("migrate", "scan", str(work), "--only")
    assert "av migrate from git" in text and "ollama" not in text and "in AV" in text
    empty = tmp_path / "empty"
    empty.mkdir()
    assert "Nothing found" in av("migrate", "scan", str(empty), "--only")


def test_what_cannot_be_read_is_passed_over(tmp_path, monkeypatch):
    for n in range(3):
        write(tmp_path / "f" / str(n), b"abc")
    monkeypatch.setattr(scan, "ENTRIES", 2)
    assert scan.size_of(tmp_path / "f") == (6, True)
    assert scan.size_of(tmp_path / "gone") == (0, False)
    assert list(scan._inside(tmp_path / "gone")) == [tmp_path / "gone"]

    class Broken:
        def detect(self, location):
            raise OSError("denied")

    monkeypatch.setattr(scan.adapters, "create", lambda name, context=None: Broken())
    assert scan._recognise(tmp_path, ["git"]) == ""


def project(root: Path, **files: bytes) -> Path:
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    for key, value in (("user.name", "Bo"), ("user.email", "bo@example.invalid")):
        git(root, "config", key, value)
    for name, content in files.items():
        write(root / name, content)
    git(root, "add", ".")
    git(root, "commit", "-qm", "one")
    return root


def test_several_projects_move_and_one_failure_does_not_stop_the_rest(tmp_path):
    first, second = project(tmp_path / "a", f=b"1"), project(tmp_path / "b", f=b"2")
    broken = tmp_path / "nothing-there"
    planned = json.loads(av("--output", "json", "migrate", str(first), str(second), "--dry-run"))["data"]["projects"]
    assert [p["state"] for p in planned] == ["planned", "planned"] and not (first / ".av").exists()
    runner = test_export.CliRunner()
    refused = runner.invoke(test_export.cli, ["migrate", str(first), str(second)])
    assert refused.exit_code == 15 and "--yes" in refused.output
    assert runner.invoke(test_export.cli, ["migrate", str(first), str(second), "--into", str(tmp_path)]).exit_code == 15
    result = runner.invoke(test_export.cli, ["--output", "json", "migrate", str(first), str(broken), str(second), "--yes"])
    assert result.exit_code == 30, result.output
    rows = json.loads(result.output)["error"]["data"]["projects"]
    assert sorted(r["state"] for r in rows) == ["failed", "finalised", "finalised"]
    assert (first / ".av").is_dir() and (second / ".av").is_dir()


def test_several_projects_are_confirmed_once(tmp_path, monkeypatch):
    guided = test_export.cli.get_command(None, "migrate").get_command(None, "guided").callback

    first, second = project(tmp_path / "a", f=b"1"), project(tmp_path / "b", f=b"2")
    monkeypatch.setitem(guided.__globals__, "_at_terminal", lambda: True)
    runner = test_export.CliRunner()
    said_no = runner.invoke(test_export.cli, ["migrate", str(first), str(second)], input="n\n")
    assert "Nothing was changed" in said_no.output and not (first / ".av").exists()
    said_yes = runner.invoke(test_export.cli, ["migrate", str(first), str(second)], input="y\n")
    assert said_yes.exit_code == 0 and said_yes.output.count("[y/N]") == 1, said_yes.output
    assert said_yes.output.count("finalised") == 2
    again = json.loads(av("--output", "json", "migrate", str(first), str(second), "--yes"))
    assert [p["state"] for p in again["data"]["projects"]] == ["finalised", "finalised"]

    def broken(*args, **kwargs):
        raise OSError("disk gone")

    from av_integrations.migration import engine

    monkeypatch.setattr(engine, "prepare", broken)
    write(first / "g", b"new")
    write(second / "g", b"new")
    for root in (first, second):
        git(root, "add", "g")
        git(root, "commit", "-qm", "two")
    failed = runner.invoke(test_export.cli, ["migrate", str(first), str(second), "--yes"])
    assert failed.exit_code == 30 and failed.output.count("disk gone") == 2
