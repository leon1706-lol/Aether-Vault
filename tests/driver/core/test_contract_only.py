"""The Driver reaches Aether-Vault through the storage contract and nothing else: no second engine."""
import ast
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[3] / "packaging" / "aether-vault-driver" / "av_driver"


def imported(tree: ast.AST):
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            if node.module == "av_sdk":
                yield from (f"av_sdk.{alias.name}" for alias in node.names)
            else:
                yield node.module


def test_only_the_storage_contract_is_imported():
    found = [f"{path.relative_to(PACKAGE).as_posix()}: {name}"
             for path in sorted(PACKAGE.rglob("*.py"))
             for name in imported(ast.parse(path.read_text(encoding="utf-8")))
             if name.partition(".")[0] in ("av_core", "av_engine", "av_cli", "av_sdk", "av_server", "av_plugins", "av_main", "aether_core")
             and name != "av_sdk.storage"]
    assert found == []
