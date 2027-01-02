"""`scripts/new_area.py` and `new_operation.py` write the files of an area with a first test that fails on purpose."""
from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import new_area  # noqa: E402
import new_operation  # noqa: E402


def test_an_area_gets_every_surface_and_a_first_failing_test(tmp_path, capsys):
    assert new_area.main(["big_fleet", "--root", str(tmp_path)]) == 0
    folder = tmp_path / "python" / "av_areas" / "big_fleet"
    for path in ("area.py", "contracts.py", "service.py", "command.py", "sdk.py", "server/routes.py", "README.md"):
        assert (folder / path).is_file(), path
    for source in tmp_path.rglob("*.py"):
        ast.parse(source.read_text(encoding="utf-8"))
    declared = (folder / "area.py").read_text(encoding="utf-8")
    assert 'Command("big-fleet", "big_fleet_group")' in declared and 'ships="main"' in declared
    assert "pytest.fail" in (tmp_path / "tests" / "areas" / "big_fleet" / "test_area_big_fleet_first.py").read_text("utf-8")
    assert "next: python scripts/build_registry.py" in capsys.readouterr().out


def test_a_lite_area_ships_with_lite(tmp_path):
    new_area.create(tmp_path, "small", "lite")
    assert 'edition="lite"' in (tmp_path / "python" / "av_areas" / "small" / "area.py").read_text(encoding="utf-8")


@pytest.mark.parametrize("name", ["2x", "Big", "class", "a-b"])
def test_a_name_python_cannot_use_is_refused(tmp_path, capsys, name):
    assert new_area.main([name, "--root", str(tmp_path)]) == 1
    assert "not a lower-case Python name" in capsys.readouterr().out
    assert not (tmp_path / "python").exists()


def test_an_area_is_not_written_twice(tmp_path, capsys):
    new_area.create(tmp_path, "once")
    assert new_area.main(["once", "--root", str(tmp_path)]) == 1
    assert "there already" in capsys.readouterr().out


def test_an_operation_is_declared_served_and_tested(tmp_path, capsys):
    new_area.create(tmp_path, "fleet")
    assert new_operation.main(["fleet", "wake_up", "--root", str(tmp_path)]) == 0
    folder = tmp_path / "python" / "av_areas" / "fleet"
    assert 'WAKE_UP = Operation(id="fleet.wake_up", run="service:wake_up"' in (folder / "area.py").read_text("utf-8")
    assert "class WakeUp:" in (folder / "contracts.py").read_text("utf-8")
    assert "def wake_up(request: contracts.WakeUp, context)" in (folder / "service.py").read_text("utf-8")
    for source in tmp_path.rglob("*.py"):
        ast.parse(source.read_text(encoding="utf-8"))
    assert "test_area_fleet_wake_up.py" in capsys.readouterr().out
    assert new_operation.main(["fleet", "wake_up", "--root", str(tmp_path)]) == 1


def test_an_area_with_folders_gets_a_service_file_and_a_listed_operation(tmp_path):
    folder = tmp_path / "python" / "av_areas" / "old"
    (folder / "service").mkdir(parents=True)
    (folder / "contracts.py").write_text("from dataclasses import dataclass\n", encoding="utf-8")
    (folder / "area.py").write_text('SHOW = 1\n\nAREA = Area(\n    name="old",\n    operations=(SHOW,),\n)\n',
                                    encoding="utf-8")
    new_operation.create(tmp_path, "old", "sweep")
    declared = (folder / "area.py").read_text(encoding="utf-8")
    assert "operations=(SHOW, SWEEP)," in declared and 'run="service.sweep:sweep"' in declared
    assert (folder / "service" / "sweep.py").is_file()
    (folder / "service" / "other.py").write_text("", encoding="utf-8")
    with pytest.raises(ValueError, match="there already"):
        new_operation.create(tmp_path, "old", "other")


@pytest.mark.parametrize("area, verb, says", [("none", "go", "there is no area"), ("x", "Go", "not a lower-case")])
def test_what_cannot_be_added(tmp_path, capsys, area, verb, says):
    new_area.create(tmp_path, "x")
    assert new_operation.main([area, verb, "--root", str(tmp_path)]) == 1
    assert says in capsys.readouterr().out


def test_an_area_file_without_a_declaration_is_left_alone(tmp_path):
    folder = tmp_path / "python" / "av_areas" / "odd"
    folder.mkdir(parents=True)
    (folder / "area.py").write_text("X = 1\n", encoding="utf-8")
    (folder / "contracts.py").write_text("", encoding="utf-8")
    (folder / "service.py").write_text("", encoding="utf-8")
    with pytest.raises(ValueError, match="no `AREA = Area"):
        new_operation.create(tmp_path, "odd", "go")
