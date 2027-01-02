"""Running the Lean toolchain."""
from __future__ import annotations

import os


def lake_env() -> dict[str, str]:
    """The process environment, with ELAN_HOME pointing at `$AV_ELAN_HOME` when that is set."""
    env = dict(os.environ)
    if os.environ.get("AV_ELAN_HOME"):
        env["ELAN_HOME"] = os.environ["AV_ELAN_HOME"]
    return env
