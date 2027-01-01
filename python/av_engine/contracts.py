"""The published JSON contracts."""
from __future__ import annotations

import json


_CONTRACT_SCHEMA_NAMES = (
    "envelope-1.0", "event-1.0", "run-1.0", "webhook-payload-1.0", "semdiff-1.0", "avh-2.0",
    # v1.3.1 RSI additions
    "improver-1.0", "change-set-1.0", "policy-pack-1.0", "eval-suite-1.0",
    "tool-manifest-1.0", "action-log-1.0",
    # v1.3.2 enterprise readiness additions
    "backup-manifest-1.0",
    "tag-1.0", "show-1.0", "reflog-1.0",
    # v1.15.0 AV Driver
    "driver-ipc-1.0", "driver-capabilities-1.0",
)


def load_contract_schema(name: str) -> dict:
    """Loads and parses one of the published contracts under av_cli/schemas/<name>.schema.json
    (see docs/agents/contracts.md for the full list). Uses importlib.resources so this works from
    an installed wheel, not just a checkout."""
    import importlib.resources as resources

    if name not in _CONTRACT_SCHEMA_NAMES:
        raise FileNotFoundError(
            f"unknown contract schema '{name}' — expected one of {_CONTRACT_SCHEMA_NAMES}"
        )
    ref = resources.files("av_cli").joinpath("schemas", f"{name}.schema.json")
    with resources.as_file(ref) as path:
        return json.loads(path.read_text(encoding="utf-8"))
