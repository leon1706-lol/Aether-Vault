"""`setup.py` lists the packages by hand; an editable install hides one that is missing, a built one does not."""
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def computed(tree: ast.Module, call: ast.Call) -> list[str]:
    """What a `*function()` in the list gives, run from setup.py's own definition."""
    function = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == call.func.id)
    namespace = {"Path": Path, "__file__": str(ROOT / "setup.py")}
    exec(compile(ast.Module(body=[function], type_ignores=[]), "setup.py", "exec"), namespace)
    return namespace[call.func.id]()


def test_every_package_folder_is_shipped():
    listed: set[str] = set()
    tree = ast.parse((ROOT / "setup.py").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.keyword) and node.arg == "packages":
            for item in node.value.elts:
                listed |= set(computed(tree, item.value)) if isinstance(item, ast.Starred) else {ast.literal_eval(item)}
    source = ROOT / "python"
    found = {".".join(path.parent.relative_to(source).parts) for path in source.rglob("__init__.py")}
    assert found - listed == set()
