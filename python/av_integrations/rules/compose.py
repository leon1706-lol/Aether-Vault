"""Several systems of one project as one history: every revision once, and a run is linked to a commit only when it
names that commit itself. Proven in `formal/AetherVaultFormal/MigrationCompose.lean`."""
from __future__ import annotations

from collections.abc import Sequence


def join(history: Sequence[str], runs: Sequence[tuple[str, str, str]]) -> tuple[list[tuple[str, str]], list[tuple[str, str, str]]]:
    """`history` are the revisions of Git or DVC, `runs` are `(system, id, commit it names)`. Returns every
    `(system, id)`, the history's under the system "", and the links `(system, id, commit)`."""
    items = [("", revision) for revision in history] + [(system, run) for system, run, _ in runs]
    known = set(history)
    return items, [(system, run, commit) for system, run, commit in runs if commit in known]
