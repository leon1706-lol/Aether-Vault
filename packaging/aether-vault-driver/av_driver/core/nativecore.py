"""The compiled core (`av_driver._core`). `AV_DRIVER_CORE`, or else the `core` setting, picks `auto` (the compiled core where it
was built), `native` (refuse without it) or `python`. Both cores give the same answers; the tests hold them to it."""
from __future__ import annotations

import os
from typing import Any

from av_driver.errors import DriverError

VARIABLE = "AV_DRIVER_CORE"
CHOICES = ("auto", "native", "python")


def choice() -> str:
    asked = os.environ.get(VARIABLE, "").strip().lower()
    if not asked:
        from av_driver.core import config

        try:
            asked = str(config.effective_settings(config.load())["core"])
        except DriverError:  # a damaged config file is reported where it is loaded to be used
            asked = "auto"
    if asked not in CHOICES:
        raise DriverError("validation", f"{VARIABLE} is one of {', '.join(CHOICES)}")
    return asked


def built() -> Any | None:
    try:
        from av_driver import _core
    except ImportError:
        return None
    return _core


def core() -> Any | None:
    """The compiled module to use, or None for the Python code."""
    asked = choice()
    if asked == "python":
        return None
    module = built()
    if module is None and asked == "native":
        raise DriverError("driver_required", f"the compiled core was not built here ({VARIABLE}=native or the `core` setting)")
    return module


def describe() -> tuple[str, str]:
    """(which core runs, why) for `av driver status` and `doctor`."""
    asked = choice()
    if asked == "python":
        return "python", "chosen"
    if built() is None:
        return "python", "the compiled core was not built here"
    return "native", "chosen" if asked == "native" else "built"
