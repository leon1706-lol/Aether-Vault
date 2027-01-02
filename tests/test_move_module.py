"""scripts/move_module.py moves a module and keeps its old name; and every module path of 1.16 still imports."""
from __future__ import annotations

import importlib
import re
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import move_module  # noqa: E402
from _isolated_env import subprocess_env  # noqa: E402

MODULES = (Path(__file__).parent / "golden" / "modules-1.16.txt").read_text(encoding="utf-8").split()

#: The real table of old names, with nothing in it.
TABLE = re.sub(r"(MOVED = \{\n).*?(\}\n)", r"\1\2", (Path(__file__).resolve().parents[1] / "python/av_core/moved.py")
               .read_text(encoding="utf-8"), flags=re.S)
TABLE = re.sub(r"PACKAGES = frozenset\(.*\)", "PACKAGES = frozenset({})", TABLE)

TREE = {
    "python/av_core/__init__.py": "",
    "python/av_core/moved.py": TABLE,
    "python/av_cli/__init__.py": "",
    "python/av_cli/helper.py": "NAME = 'helper'\n",
    "python/av_cli/box.py": "from .helper import NAME\n\nVALUE = NAME + ' in a box'\n",
    "python/av_cli/user.py": "from . import box, helper as h\nfrom .box import VALUE\n\nSEEN = (box.VALUE, h.NAME, VALUE)\n",
    "python/av_cli/pack/__init__.py": "from .part import PART\n",
    "python/av_cli/pack/part.py": "from ..helper import NAME\n\nPART = NAME\n",
    "python/av_cli/asks.py": "from av_cli import box\nfrom python.av_cli import box as b, helper\nfrom av_cli import box  # kept\n",
    "python/av_cli/many.py": "from av_cli import (\n    box,\n)\n",
    "tests/test_x.py": 'TARGET = "av_cli.box.VALUE"\nOTHER = "av_cli.boxes"\n',
    "formal/inventory.json": '{"av_cli.box": {}}\n',
    ".github/workflows/ci.yml": "paths: [python/av_cli/box.py]\r\n",
    "development/CHANGELOG.md": "av_cli.box came in 1.0.\n",
    "development/phase87-ledger.json": '{"av_cli.box": "done"}\n',
    "picture.bin": "av_cli.box",
}


def _tree(root: Path) -> Path:
    for name, text in TREE.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(text.encode("utf-8"))
    return root


def _run(root: Path, code: str) -> str:
    result = subprocess.run([sys.executable, "-c", f"import sys; sys.path.insert(0, 'python'); {code}"], cwd=root,
                            capture_output=True, text=True, timeout=60, env=subprocess_env(root))
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def _read(root: Path, name: str) -> str:
    return (root / name).read_bytes().decode("utf-8")


def test_a_module_moves_and_keeps_its_old_name(tmp_path, capsys):
    root = _tree(tmp_path)
    assert move_module.main(["av_cli.box", "av_engine.box", "--root", str(root)]) == 0

    same = _run(root, "import av_cli.box, av_engine.box, av_cli.user; "
                      "print(av_cli.box is av_engine.box, av_cli.user.SEEN)")
    assert same == "True ('helper in a box', 'helper', 'helper in a box')"
    assert "from av_cli.helper import NAME" in _read(root, "python/av_engine/box.py")
    user = _read(root, "python/av_cli/user.py")
    assert "from av_engine import box\nfrom . import helper as h\nfrom av_engine.box import VALUE" in user
    asks = _read(root, "python/av_cli/asks.py")
    assert asks == "from av_engine import box\nfrom python.av_engine import box as b\nfrom python.av_cli import helper\nfrom av_engine import box  # kept\n"
    assert _read(root, "tests/test_x.py") == 'TARGET = "av_engine.box.VALUE"\nOTHER = "av_cli.boxes"\n'
    assert _read(root, "formal/inventory.json") == '{"av_engine.box": {}}\n'
    assert _read(root, ".github/workflows/ci.yml") == "paths: [python/av_engine/box.py]\r\n"
    assert _read(root, "development/CHANGELOG.md") == TREE["development/CHANGELOG.md"]
    assert _read(root, "development/phase87-ledger.json") == TREE["development/phase87-ledger.json"]
    assert _read(root, "picture.bin") == "av_cli.box"
    assert "many.py" in capsys.readouterr().out.split("check by hand")[1]


def test_nothing_to_check_by_hand(tmp_path, capsys):
    (tmp_path / "python/av_cli").mkdir(parents=True)
    (tmp_path / "python/av_cli/__init__.py").write_bytes(b"")
    (tmp_path / "python/av_core").mkdir()
    (tmp_path / "python/av_core/__init__.py").write_bytes(b"")
    (tmp_path / "python/av_core/moved.py").write_bytes(TABLE.encode("utf-8"))
    (tmp_path / "python/av_cli/alone.py").write_bytes(b"X = 1\n")
    move_module.main(["av_cli.alone", "av_core.alone", "--root", str(tmp_path)])
    assert "check by hand" not in capsys.readouterr().out
    assert _run(tmp_path, "import av_cli.alone; print(av_cli.alone.X)") == "1"


def test_a_dry_run_changes_nothing(tmp_path, capsys):
    root = _tree(tmp_path)
    move_module.main(["av_cli.box", "av_engine.box", "--root", str(root), "--dry-run"])
    assert "would change" in capsys.readouterr().out
    assert not (root / "python/av_engine").exists() and _read(root, "formal/inventory.json") == TREE["formal/inventory.json"]


def test_a_package_moves_with_git_and_every_module_keeps_its_name(tmp_path):
    root = _tree(tmp_path)
    for arguments in (["init", "-q"], ["add", "-A"]):
        subprocess.run(["git", *arguments], cwd=root, check=True, capture_output=True)

    move_module.move(root, "av_cli.pack", "av_areas.tools.pack")

    seen = _run(root, "import av_cli.pack.part, av_areas.tools.pack.part; "
                      "print(sys.modules['av_cli.pack.part'] is sys.modules['av_areas.tools.pack.part'], av_cli.pack.PART)")
    assert seen == "True helper"
    assert (root / "python/av_areas/__init__.py").is_file() and (root / "python/av_areas/tools/__init__.py").is_file()


def test_a_second_move_installs_once_below_the_head_of_the_package(tmp_path):
    root = _tree(tmp_path)
    (root / "python/av_cli/__init__.py").write_bytes(b'''"""The command line."""\nfrom __future__ import annotations\n\nX = 1\n''')

    move_module.move(root, "av_cli.box", "av_engine.box")
    move_module.move(root, "av_cli.helper", "av_engine.helper")

    text = _read(root, "python/av_cli/__init__.py")
    assert text.count("_old_names.install()") == 1
    assert text.startswith('"""The command line."""\nfrom __future__ import annotations\n\nfrom av_core import moved')
    assert _run(root, "import av_cli, av_cli.box, av_cli.helper; print(av_cli.X, av_cli.helper.NAME)") == "1 helper"


@pytest.mark.parametrize("old, new", [("av_cli.nothing", "av_engine.nothing"), ("av_cli.box", "av_cli.helper")])
def test_it_refuses_a_missing_source_and_an_existing_target(tmp_path, old, new):
    with pytest.raises(SystemExit):
        move_module.move(_tree(tmp_path), old, new)


def test_every_module_path_of_1_16_still_imports():
    missing = []
    for name in MODULES:
        try:
            importlib.import_module(name)
        except ModuleNotFoundError as exc:
            if (exc.name or "").startswith("av_"):  # a framework that is not installed is fine
                missing.append(f"{name}: {exc}")
        except ImportError:
            pass
    assert not missing
    # An old name gives the module under its new name, never a second copy that patches and settings would miss.
    assert not [name for name in MODULES if name in sys.modules and not _named_after_its_file(sys.modules[name])]


def _named_after_its_file(module) -> bool:
    file = getattr(module, "__file__", None)
    if not file or not file.endswith(".py"):
        return True
    parts = list(Path(file).with_suffix("").parts)
    parts = parts[:-1] if parts[-1] == "__init__" else parts
    wanted = module.__name__.removeprefix("python.").split(".")
    return parts[-len(wanted):] == wanted


def test_both_halves_of_a_split_import_line_keep_its_comment():
    line = "from av_cli import index, refs  # noqa: F401\n"
    assert move_module.rewrite_absolute(line, "av_cli.index", "av_engine.index") == (
        "from av_engine import index  # noqa: F401\nfrom av_cli import refs  # noqa: F401\n")
    line = "from . import index, refs  # noqa: F401\n"
    assert move_module.rewrite_relative(line, ["av_cli"], "av_cli.index", "av_engine.index") == (
        "from av_engine import index  # noqa: F401\nfrom . import refs  # noqa: F401\n")


def test_a_moved_file_keeps_its_neighbours_over_several_lines():
    text = "from .models import (\n    DBAccount)\nfrom ..audit import (audit,\n                     other)\n"
    assert move_module.keep_neighbours(text, ["av_server", "routes"], "av_server.routes.users") == (
        "from av_server.routes.models import (\n    DBAccount)\nfrom av_server.audit import (audit,\n                     other)\n")


def test_an_import_over_several_lines_of_the_moved_module_follows_it():
    text = "from .protocol import (\n    ONE,\n)\nfrom .other import (\n    TWO,\n)\n"
    assert move_module.rewrite_relative(text, ["av_cli"], "av_cli.protocol", "av_engine.protocol") == (
        "from av_engine.protocol import (\n    ONE,\n)\nfrom .other import (\n    TWO,\n)\n")
