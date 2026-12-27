"""Named places where a test ends the process without warning, to check that nothing acknowledged is lost."""
from __future__ import annotations

import os

VARIABLE = "AV_DRIVER_FAULT"
#: Only a source checkout listens: an installed Driver ignores the variable.
_ARMED = "site-packages" not in __file__ and "dist-packages" not in __file__


def point(name: str) -> None:
    if _ARMED and os.environ.get(VARIABLE) == name:
        os._exit(77)  # pragma: no cover - the process is gone before coverage can record it
