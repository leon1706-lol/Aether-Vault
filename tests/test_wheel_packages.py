"""`setup.py` lists the packages by hand; an editable install hides one that is missing, a built one does not."""
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def computed(tree: ast.Module, call: ast.Call) -> list[str]:
    """What a `*function()` in the list gives, run from setup.py's own definition."""
    functions = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}
    wanted, needed = [call.func.id], []
    while wanted:  # the function and the helpers of setup.py it calls
        function = functions[wanted.pop()]
        if function not in needed:
            needed.append(function)
            wanted += [node.id for node in ast.walk(function) if isinstance(node, ast.Name) and node.id in functions]
    namespace = {"Path": Path, "ast": ast, "__file__": str(ROOT / "setup.py")}
    exec(compile(ast.Module(body=needed, type_ignores=[]), "setup.py", "exec"), namespace)
    return namespace[call.func.id]()


def test_every_package_folder_is_shipped():
    listed: set[str] = set()
    tree = ast.parse((ROOT / "setup.py").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.keyword) and node.arg == "packages":
            for item in node.value.elts:
                listed |= set(computed(tree, item.value)) if isinstance(item, ast.Starred) else {ast.literal_eval(item)}
    # what AV Lite leaves out, the AV Main wheel carries (packaging/aether-vault)
    listed |= set(computed(tree, ast.Call(ast.Name("main_only_packages"), [], [])))
    source = ROOT / "python"
    found = {".".join(path.parent.relative_to(source).parts) for path in source.rglob("__init__.py")}
    assert found - listed == set()
