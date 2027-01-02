"""`scripts/duplication_check.py`: a function copied under other names is found, and the repository has none."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import duplication_check  # noqa: E402

ONE = '''def total(items):
    """Adds them."""
    found = 0
    for item in items:
        found += item.size
    try:
        return round(found)
    except ValueError as error:
        raise RuntimeError(error)
'''
#: the same under other names, as a method, with other annotations and no docstring
TWO = '''class Box:
    def weigh(self, things) -> int:
        grams = 0
        for thing in things:
            grams += thing.size
        try:
            return round(grams)
        except ValueError as problem:
            raise RuntimeError(problem)
'''
OTHER = '''def total(items):
    found = 0
    for item in items:
        found += item.weight
    try:
        return round(found)
    except ValueError as error:
        raise RuntimeError(error)
'''
SHORT = "def one():\n    return 1\n"


def _tree(root: Path, **files: str) -> Path:
    (root / "python" / "pack").mkdir(parents=True)
    for name, text in files.items():
        (root / "python" / "pack" / f"{name}.py").write_text(text, encoding="utf-8")
    return root


def test_a_renamed_copy_is_one_function(tmp_path, capsys):
    plain = ONE.replace("def total", "def outer").replace("\n", "\n    ").replace("    def outer", "def outer", 1)
    root = _tree(tmp_path, one=ONE, other=OTHER, short=SHORT, again=SHORT)
    assert duplication_check.main(["--workers", "1"], root) == 0
    assert capsys.readouterr().out == "no copied functions\n"

    (root / "python" / "pack" / "two.py").write_text(TWO.replace("self, things", "things"), encoding="utf-8")
    (root / "python" / "pack" / "deep.py").write_text(f"def wrap():\n    if True:\n        {plain.replace(chr(10), chr(10) + '    ')}\n", encoding="utf-8")
    assert duplication_check.main(["--workers", "1"], root) == 1
    said = capsys.readouterr().out
    assert "python/pack/one.py:total = python/pack/two.py:Box.weigh" in said and "other.py" not in said
    assert "share one" in said


def test_generated_and_built_folders_are_not_read(tmp_path):
    root = _tree(tmp_path, one=ONE)
    for folder in ("build", "migrations"):
        (root / "python" / "pack" / folder).mkdir()
        (root / "python" / "pack" / folder / "copy.py").write_text(ONE, encoding="utf-8")
    assert duplication_check.copies(root, workers=1) == []


@pytest.mark.serial
def test_the_repository_has_no_copied_function(capsys):
    assert duplication_check.main([]) == 0, capsys.readouterr().out
