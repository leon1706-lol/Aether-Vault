"""A fake of `subprocess.Popen` must accept every keyword the real one does, so adding an
option to the code under test (e.g. `encoding=`) never breaks a fake that has drifted."""
import ast
import inspect
import subprocess
from pathlib import Path

TESTS = Path(__file__).parent


def _fake_factories():
    for path in sorted(TESTS.glob("test_*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and node.name.startswith("_fake_") and "popen" in node.name.lower():
                yield path.name, node.name


def _accepts_everything(fn) -> bool:
    params = inspect.signature(fn).parameters
    if any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()):
        return True
    real = {n for n in inspect.signature(subprocess.Popen).parameters if n != "self"}
    return real <= set(params)


def test_every_popen_fake_accepts_the_real_signature():
    import importlib

    checked = 0
    for filename, name in _fake_factories():
        module = importlib.import_module(filename[:-3])
        built = getattr(module, name)()
        assert _accepts_everything(built), f"{filename}::{name} builds a fake narrower than subprocess.Popen"
        checked += 1
    assert checked >= 1


def test_the_checker_rejects_a_narrow_fake():
    def narrow(args, cwd=None, stdout=None):
        return None

    def wide(args, cwd=None, **kwargs):
        return None

    assert not _accepts_everything(narrow)
    assert _accepts_everything(wide)
