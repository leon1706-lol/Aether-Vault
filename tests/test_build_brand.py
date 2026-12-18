import importlib.util
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "build_brand.py"
spec = importlib.util.spec_from_file_location("build_brand", SCRIPT)
brand = importlib.util.module_from_spec(spec)
spec.loader.exec_module(brand)


@pytest.fixture
def tree(tmp_path):
    source = tmp_path / "logo.svg"
    source.write_text("<svg/>")
    return source, tmp_path / "logo.svg.sha256", (tmp_path / "a" / "logo.png", tmp_path / "b" / "logo.png")


@pytest.fixture
def renderer(monkeypatch, tmp_path):
    """Stands in for node and npx; favicons go to a temporary folder."""
    calls = []

    def run(cmd, cwd):
        calls.append(cmd[0])
        if cmd[0] == "node":
            Path(cmd[3]).write_bytes(b"png" + cmd[4].encode())

    monkeypatch.setattr(brand, "_run", run)
    favicons = tuple(tmp_path / "icons" / name for name in ("favicon.ico", "favicon.svg", "apple-touch-icon.png"))
    return calls, favicons


def test_the_repository_copies_match_the_svg():
    assert brand.stale() == [], "run `python scripts/build_brand.py` after editing development/brand/logo.svg"
    assert brand.main(["--check"]) == 0


def test_build_renders_every_copy_updates_the_stamp_and_regenerates_icons(tree, renderer):
    source, stamp, copies = tree
    calls, favicons = renderer
    for copy in copies:
        copy.parent.mkdir()
        copy.write_bytes(b"png")
    assert brand.stale(source, stamp, copies) == ["logo.svg.sha256"]
    brand.build(source, stamp, copies, favicons=favicons)
    assert brand.stale(source, stamp, copies + favicons) == []
    assert calls == ["node"] * 5 + ["npx"]
    ico, svg, touch = (f.read_bytes() for f in favicons)
    assert ico[:6] == b"\x00\x00\x01\x00\x02\x00" and ico.endswith(b"png48") and svg == b"<svg/>" and touch == b"png180"
    source.write_text("<svg changed/>")
    assert brand.stale(source, stamp, copies) == ["logo.svg.sha256"]


def test_build_can_skip_the_desktop_icons(tree, renderer):
    source, stamp, copies = tree
    calls, favicons = renderer
    brand.build(source, stamp, copies, icons=False, favicons=favicons)
    assert calls == ["node"] * 5


def test_ico_points_at_each_image():
    data = brand.ico({32: b"abc", 256: b"de"})
    assert data[6] == 32 and data[22] == 0 and data[-5:] == b"abcde" and len(data) == 6 + 32 + 5


def test_missing_copies_are_reported(tree):
    source, stamp, copies = tree
    stamp.write_text(brand.digest(source) + "\n")
    copies[0].parent.mkdir()
    copies[0].write_bytes(b"png")
    assert brand.stale(source, stamp, copies) == [copies[1].as_posix()]


def test_main_check_reports_and_main_build_runs(monkeypatch, capsys):
    monkeypatch.setattr(brand, "stale", lambda: ["x.png"])
    assert brand.main(["--check"]) == 1 and "stale: x.png" in capsys.readouterr().out
    built = []
    monkeypatch.setattr(brand, "build", lambda: built.append(1))
    assert brand.main([]) == 0 and built


def test_run_invokes_the_command_with_check(monkeypatch, tmp_path):
    seen = {}
    monkeypatch.setattr(brand.subprocess, "run", lambda cmd, cwd, check, shell: seen.update(cmd=cmd, check=check))
    brand._run(["echo"], tmp_path)
    assert seen == {"cmd": ["echo"], "check": True}
