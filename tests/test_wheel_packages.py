"""`setup.py` lists the packages by hand; an editable install hides one that is missing, a built one does not."""
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_every_package_folder_is_shipped():
    listed: set[str] = set()
    for node in ast.walk(ast.parse((ROOT / "setup.py").read_text(encoding="utf-8"))):
        if isinstance(node, ast.keyword) and node.arg == "packages":
            listed |= set(ast.literal_eval(node.value))
    source = ROOT / "python"
    found = {".".join(path.parent.relative_to(source).parts) for path in source.rglob("__init__.py")}
    assert found - listed == set()
