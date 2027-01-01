"""One line about upgrading, only when a plan limit was just hit: at most once a week, never for machines."""
from __future__ import annotations

import contextlib
import json
import os
import sys
import time

from av_engine import fsutil

WEEK = 7 * 24 * 3600
TEXT = {
    "storage_full": "More storage: `av billing status` shows the options, or connect your own bucket (Enterprise).",
    "trial_ended": "Your trial ended; `av billing upgrade` keeps writing to the cloud. Local work is unaffected.",
    "no_plan": "Cloud writing needs a plan: `av billing upgrade`.",
    "not_in_plan": "A higher plan includes this: `av billing status`.",
}
CI_VARIABLES = ("CI", "GITHUB_ACTIONS", "GITLAB_CI", "BUILD_NUMBER", "TEAMCITY_VERSION")


def _path():
    return fsutil.USER_CONFIG_DIR / "hints.json"


def _load() -> dict:
    try:
        data = json.loads(fsutil.read_text_with_retry(_path()))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(data: dict) -> None:
    with contextlib.suppress(OSError):
        _path().parent.mkdir(parents=True, exist_ok=True)
        fsutil.atomic_write_json(_path(), data)


def enabled() -> bool:
    return not _load().get("off") and not os.environ.get("AV_NO_HINTS")


def set_enabled(on: bool) -> None:
    _save({**_load(), "off": not on})


def show(reason: str, now: float | None = None) -> bool:
    """Prints the hint to stderr when a person is there to read it. True when it was printed."""
    from av_core.outputmode import current_output_mode

    text = TEXT.get(reason)
    now = time.time() if now is None else now
    if (not text or not enabled() or current_output_mode() == "json" or any(os.environ.get(v) for v in CI_VARIABLES)
            or not sys.stderr.isatty() or now - _load().get("shown_at", 0) < WEEK):
        return False
    print(f"Tip: {text} (turn tips off with `av stats --hints off`)", file=sys.stderr)
    _save({**_load(), "shown_at": now})
    return True
