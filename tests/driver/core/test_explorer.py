"""File manager menu entries: created and removed per user, the path always one argument, gone with `off` and `uninstall`."""
from __future__ import annotations

import subprocess
import sys

import pytest
from click.testing import CliRunner

from av_cli import main
from av_driver import api
from av_driver.core import explorer

HOSTILE = r'C:\My Models & "stuff" %PATH% $(x)'


@pytest.fixture(autouse=True)
def clean(monkeypatch, tmp_path):
    monkeypatch.setattr(explorer.Path, "home", classmethod(lambda cls: tmp_path / "home"))
    yield
    explorer.remove()


def test_install_and_remove_on_this_platform():
    assert not explorer.wanted() and explorer.remove() == 0
    made = explorer.install()
    assert len(made) == len(explorer.ACTIONS) and explorer.wanted()
    assert explorer.remove(forget=False) == len(explorer.ACTIONS) and explorer.wanted()
    explorer.restore()
    assert explorer.remove() == len(explorer.ACTIONS) and not explorer.wanted()
    explorer.restore()
    assert explorer.remove() == 0


@pytest.mark.parametrize("platform", ["linux", "darwin"])
def test_the_other_file_managers(monkeypatch, platform):
    monkeypatch.setattr(explorer.sys, "platform", platform)
    made = explorer.install()
    assert len(made) == 4
    text = "".join(p.read_text(encoding="utf-8") for p in explorer.Path.home().rglob("*") if p.is_file())
    assert "explorer run mount" in text and "Show differences" in text + " ".join(made)
    assert explorer.remove() == 4 and explorer.remove() == 0


def test_the_windows_command_passes_the_path_as_one_argument():
    line = explorer.windows_command("mount")
    assert line.endswith('"%1"') and "cmd" not in line.lower().split("python")[0]
    if sys.platform == "win32":
        code = "import sys; print(repr(sys.argv[1:]))"
        args = subprocess.list2cmdline([sys.executable, "-c", code]) + " " + subprocess.list2cmdline([HOSTILE])
        out = subprocess.run(args, capture_output=True, text=True, check=True).stdout
        assert out.strip() == repr([HOSTILE])


def test_off_takes_them_away_and_on_brings_them_back(monkeypatch):
    runner = CliRunner()
    assert "4 menu entries" in runner.invoke(main.cli, ["driver", "explorer", "install"]).output
    api.switch_off()
    assert explorer.remove(forget=False) == 0
    api.switch_on()
    assert explorer.remove(forget=False) == 4
    api.uninstall()
    assert not explorer.wanted()
    assert "Removed" in runner.invoke(main.cli, ["driver", "explorer", "remove"]).output


def test_what_the_entries_run(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(api, "mount", lambda path, repo_root=None, **kw: calls.append(("mount", path, kw["repo"])) or {})
    monkeypatch.setattr(api, "unmount", lambda target, discard=False: calls.append(("unmount", target)) or {})
    monkeypatch.setattr(api, "overlay_diff", lambda target: {"added": ["a.txt"], "modified": [], "removed": []})
    runner = CliRunner()
    folder = tmp_path / "a repo & more"
    folder.mkdir()
    shown = runner.invoke(main.cli, ["driver", "explorer", "run", "mount", str(folder)])
    assert shown.exit_code == 0, shown.output
    assert calls[0] == ("mount", str(folder) + "-view", str(folder)) and (tmp_path / "a repo & more-view").is_dir()
    assert "added: a.txt" in runner.invoke(main.cli, ["driver", "explorer", "run", "differences", str(folder)]).output
    assert "Unmounted" in runner.invoke(main.cli, ["driver", "explorer", "run", "unmount", str(folder)]).output
    monkeypatch.setattr(api, "overlay_diff", lambda target: {"added": [], "modified": [], "removed": []})
    assert "Nothing changed" in runner.invoke(main.cli, ["driver", "explorer", "run", "differences", str(folder)]).output


def test_asking_a_file_where_it_came_from(monkeypatch, tmp_path):
    found = {"file": "a.txt", "commit": "c" * 64, "changed": False, "pieces": [{"name": "", "digest": "d" * 64, "size": 3, "state": "not read yet", "verified_at": None}]}
    monkeypatch.setattr(api, "provenance", lambda path: found)
    shown = CliRunner().invoke(main.cli, ["driver", "explorer", "run", "origin", str(tmp_path / "a.txt")])
    assert "a.txt of commit cccccccccccc" in shown.output and "not read yet" in shown.output
    assert explorer.targets("origin") != explorer.targets("mount") and "public.item" in explorer.workflow("origin")[0]
