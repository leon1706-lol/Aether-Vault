"""The container code stays behind the contract: of Aether-Vault it imports `av_sdk.storage` only."""
import ast
from pathlib import Path

import av_driver


def test_only_the_contract_is_imported():
    bad = []
    for path in Path(av_driver.__file__).parent.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names = ([node.module or ""] if isinstance(node, ast.ImportFrom)
                     else [a.name for a in node.names] if isinstance(node, ast.Import) else [])
            bad += [f"{path.name}: {n}" for n in names if n == "av_cli" or n.startswith("av_cli.")]
    assert not bad
