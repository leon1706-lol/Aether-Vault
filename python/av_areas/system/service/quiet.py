"""Quiet mode: staying out of the way of a game, a presentation or a battery."""
from __future__ import annotations

import time

from av_engine import quiet, quiet_rules

from .. import contracts


def status(request: contracts.Nothing, context) -> dict:
    return quiet.status()


def turn_on(request: contracts.QuietOn, context) -> dict:
    until = int(time.time()) + request.seconds if request.seconds else 0
    quiet.save({**quiet.load(), "mode": quiet_rules.ON, "until": until})
    return quiet.status()


def turn_off(request: contracts.Nothing, context) -> dict:
    quiet.save({**quiet.load(), "mode": quiet_rules.OFF, "until": 0})
    return quiet.status()


def automatic(request: contracts.QuietPrograms, context) -> dict:
    settings = quiet.load()
    gone = {name.lower() for name in request.removed}
    programs = [p for p in settings["programs"] if p.lower() not in gone]
    for name in request.added:
        if name.lower() not in {p.lower() for p in programs}:
            programs.append(name)
    quiet.save({**settings, "mode": quiet_rules.AUTO, "until": 0, "programs": programs})
    return quiet.status()
