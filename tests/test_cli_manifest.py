"""scripts/build_cli_manifest.py: the desktop app knows every command, and a new one needs a decision."""
import importlib.util
import json
import runpy
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "build_cli_manifest.py"
spec = importlib.util.spec_from_file_location("build_cli_manifest", SCRIPT)
manifest = importlib.util.module_from_spec(spec)
spec.loader.exec_module(manifest)


@pytest.fixture(scope="module")
def found():
    return manifest.commands()


def test_every_command_has_a_screen_or_a_written_exemption(found):
    assert manifest.unplaced(found) == [], "add it to SECTIONS or EXEMPT in scripts/build_cli_manifest.py"
    assert manifest.main(["--check"]) == 0, "run `python scripts/build_cli_manifest.py`"


def test_the_bridge_never_runs_key_commands(found):
    by_path = {" ".join(c["path"]): c for c in found}
    assert all(not c["bridge"] for name, c in by_path.items() if name.startswith("owner "))
    assert by_path["commit"]["bridge"] and by_path["commit"]["section"] == "Work"
    assert not by_path["account pin"]["bridge"] and by_path["account list"]["bridge"]
    for name in ("trash empty", "project delete", "backend stop", "billing cancel", "reset"):
        assert by_path[name]["destructive"], name
    assert not by_path["status"]["destructive"]


def test_parameters_describe_the_forms(found):
    by_path = {" ".join(c["path"]): c for c in found}
    params = {p["name"]: p for p in by_path["billing upgrade"]["params"]}
    assert params["plan"]["type"] == "choice" and "team" in params["plan"]["choices"] and params["plan"]["required"]
    assert params["users"]["type"] == "int" and params["private"]["type"] == "flag"
    assert params["company"]["flag"] == "--company"
    assert {p["name"]: p for p in by_path["add"]["params"]}[
        by_path["add"]["params"][0]["name"]]["multiple"]


def test_stale_files_and_unplaced_commands_are_reported(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(manifest, "MANIFEST", tmp_path / "m.json")
    monkeypatch.setattr(manifest, "PARITY", tmp_path / "docs" / "p.md")
    assert manifest.main(["--check"]) == 1 and not (tmp_path / "m.json").exists()
    assert manifest.main([]) == 0 and json.loads((tmp_path / "m.json").read_bytes())["sections"][0] == "Work"
    assert "Not run by the app" in (tmp_path / "docs" / "p.md").read_text(encoding="utf-8")
    assert manifest.main(["--check"]) == 0
    monkeypatch.setattr(manifest, "SECTIONS", {"Work": ("status",)})
    assert manifest.main([]) == 1
    assert "without a section" in capsys.readouterr().out


def test_entry_point(monkeypatch):
    monkeypatch.setattr("sys.argv", ["build_cli_manifest.py", "--check"])
    with pytest.raises(SystemExit) as stop:
        runpy.run_path(str(SCRIPT), run_name="__main__")
    assert stop.value.code == 0
