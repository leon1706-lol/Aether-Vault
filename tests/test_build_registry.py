"""`scripts/build_registry.py` writes `av_areas.registry` from every `area.py` and refuses a bad declaration."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
from _isolated_env import subprocess_env

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import build_registry  # noqa: E402

from av_core.area import Area, Command, Operation, Screen  # noqa: E402


def area(name, **more) -> Area:
    return Area(**{"name": name, "edition": "main", **more})


def test_the_registry_of_this_checkout_is_up_to_date(capsys):
    assert build_registry.main(["--check"]) == 0, capsys.readouterr().out


def test_the_generated_tables_name_the_declared_areas():
    from av_areas import registry

    assert set(registry.AREAS) == {declared.name for declared in build_registry.load(ROOT)}


def test_a_declaration_becomes_plain_tables():
    declared = area("echo", commands=(Command("echo", "group"), Command("say", "say", "lite")), scopes=("echo:write",),
                    operations=(Operation("echo.say", "service:say", str, str),), kinds=("Note",), routes="server.routes:router",
                    screens=(Screen("/echo", "Tools", "Echo"),), error_codes=("x",), alert_kinds=("y",), plan_features=("z",))
    namespace: dict = {}
    exec(build_registry.render([declared]), namespace)
    assert namespace["AREAS"] == {"echo": "main"}
    assert namespace["COMMANDS"] == {"echo": ("av_areas.echo.command", "group", "main"),
                                     "say": ("av_areas.echo.command", "say", "lite")}
    assert namespace["OPERATIONS"] == {"echo.say": "av_areas.echo.area"}
    assert namespace["ROUTES"] == ("av_areas.echo.server.routes:router",)
    assert namespace["SCREENS"] == (("/echo", "Tools", "Echo", "main", False),)
    assert (namespace["KINDS"], namespace["SCOPES"], namespace["ERROR_CODES"], namespace["ALERT_KINDS"], namespace["PLAN_FEATURES"]) \
        == (("Note",), ("echo:write",), ("x",), ("y",), ("z",))


@pytest.mark.parametrize("declared, says", [
    ([area("a", needs=("b",))], "which is no area"),
    ([area("a", needs=("b",)), area("b", needs=("a",))], "in a circle: a -> b -> a"),
    ([area("a", commands=(Command("x", "x"),)), area("b", commands=(Command("x", "x"),))], "the command x"),
    ([area("a", kinds=("K",)), area("b", kinds=("K",))], "the lifecycle kind K"),
    ([area("a", screens=(Screen("/s", "g", "l"),)), area("b", screens=(Screen("/s", "g", "l"),))], "the screen /s"),
    ([area("a", edition="pro")], "unknown edition"),
])
def test_what_two_or_more_areas_may_not_do(declared, says):
    assert any(says in problem for problem in build_registry.problems(declared))


def test_two_areas_may_not_declare_the_same_sdk_method(tmp_path):
    for name in ("a", "b"):
        (tmp_path / "python" / "av_areas" / name).mkdir(parents=True)
        (tmp_path / "python" / "av_areas" / name / "sdk.py").write_text(
            "class Methods:\n    def shared(self):\n        pass\n", encoding="utf-8")
    declared = [area("a", sdk="sdk:Methods"), area("b", sdk="sdk:Methods")]
    assert any("the SDK method shared" in problem for problem in build_registry.problems(declared, tmp_path))


def test_the_sdk_loads_an_area_only_when_one_of_its_methods_is_used():
    code = ("import sys; sys.path.insert(0, 'python'); from av_sdk import Repo; "
            "loaded = lambda: sorted(m for m in sys.modules if m.startswith('av_areas.') and m != 'av_areas.registry'); "
            "before = loaded(); Repo.run_start; print(before, 'av_areas.runs.sdk' in loaded(), 'av_areas.agents' in loaded())")
    done = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=60,
                          env=subprocess_env(ROOT))
    assert done.stdout.strip() == "[] True False", done.stderr


def test_areas_that_share_a_needed_area_are_no_circle():
    declared = [area("a", needs=("b", "c")), area("b", needs=("c",)), area("c")]
    assert build_registry.problems(declared) == []


def _checkout(tmp_path: Path, name: str, body: str) -> Path:
    folder = tmp_path / "python" / "av_areas" / name
    folder.mkdir(parents=True)
    (folder / "area.py").write_text(body, encoding="utf-8")
    return tmp_path


@pytest.fixture
def fresh_areas(monkeypatch):
    """`av_areas` found in the folder a test builds, not the checkout's."""
    for module in [m for m in sys.modules if m == "av_areas" or m.startswith("av_areas.")]:
        monkeypatch.delitem(sys.modules, module)
    yield
    for module in [m for m in sys.modules if m == "av_areas" or m.startswith("av_areas.")]:
        del sys.modules[module]


def test_write_then_check(tmp_path, capsys, fresh_areas):
    root = _checkout(tmp_path, "trial", "from av_core.area import Area\nAREA = Area(name='trial', edition='main')\n")
    assert build_registry.main(["--root", str(root), "--check"]) == 1
    assert "out of date" in capsys.readouterr().out
    assert build_registry.main(["--root", str(root)]) == 0
    assert "'trial': 'main'" in (root / "python" / "av_areas" / "registry.py").read_text(encoding="utf-8")
    assert build_registry.main(["--root", str(root), "--check"]) == 0


def test_a_bad_declaration_writes_nothing(tmp_path, capsys, fresh_areas):
    root = _checkout(tmp_path, "trial", "from av_core.area import Area\nAREA = Area(name='trial', edition='pro')\n")
    assert build_registry.main(["--root", str(root)]) == 1
    assert "unknown edition" in capsys.readouterr().out
    assert not (root / "python" / "av_areas" / "registry.py").exists()


def test_the_generated_main_lists_come_from_the_declarations():
    declared = [area("a", ships="main", commands=(Command("a", "a"),)),
                area("b", edition="lite", main_parts=("fleet",),
                     commands=(Command("b", "b", main_only=("sync", "job run"), main_options=("--all",)),
                               Command("fleet", "fleet", "main", "fleet.command")))]
    namespace: dict = {}
    exec(build_registry.render(declared), namespace)
    assert namespace["MAIN_ONLY"] == ("av_areas.a", "av_areas.b.fleet")
    assert namespace["MAIN_SUBCOMMANDS"] == {"b": ("sync",), "b job": ("run",)}
    assert namespace["MAIN_OPTIONS"] == {"b": ("--all",)}
    assert build_registry.problems(declared) == []


@pytest.mark.parametrize("declared, says", [
    (area("a", ships="pro"), "ships in unknown wheel"),
    (area("a", edition="lite", ships="main"), "must be a Main area"),
    (area("a", edition="lite", main_parts=("fleet",), commands=(Command("x", "x", module="fleet.command"),)),
     "AV Lite does not install its module"),
    (area("a", commands=(Command("x", "x", main_only=("y",)),)), "marks no Main parts"),
])
def test_what_a_wheel_cannot_hold(declared, says):
    assert any(says in problem for problem in build_registry.problems([declared]))


def test_a_command_module_that_misses_a_package_stops_the_build(tmp_path, monkeypatch):
    folder = tmp_path / "python" / "av_areas" / "lacking"
    folder.mkdir(parents=True)
    (folder / "command.py").write_bytes(b"import no_such_package_anywhere\n")
    import av_areas

    monkeypatch.setattr(av_areas, "__path__", [*av_areas.__path__, str(folder.parent)])
    monkeypatch.setattr(sys, "path", list(sys.path))
    with pytest.raises(ModuleNotFoundError, match="no_such_package_anywhere"):
        build_registry.command_help([area("lacking", commands=(Command("lack", "lack"),))], tmp_path)
