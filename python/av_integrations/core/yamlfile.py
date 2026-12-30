"""YAML from a source that is not trusted: plain values only, bounded in size."""
from __future__ import annotations

from typing import Any

from av_plugin_sdk.errors import Damaged, Unsupported

LIMIT = 16 * 1024 * 1024


def load_yaml(data: bytes, name: str) -> dict[str, Any]:
    """The mapping in `data`, or {} when it holds something else."""
    try:
        import yaml
    except ImportError:
        raise Unsupported(f"reading {name} needs PyYAML",
                          next_step='Install it with `pip install "aether-vault-lite[migration]"`.') from None
    if len(data) > LIMIT:
        raise Damaged(f"{name} is too large")
    try:
        document = yaml.safe_load(data)  # builds plain values only, never objects
    except (yaml.YAMLError, RecursionError) as error:
        raise Damaged(f"{name} is not valid YAML") from error
    return document if isinstance(document, dict) else {}
