"""What is still to do after a stop: the revisions not imported yet, and the refs not moved yet. Proven in
`formal/AetherVaultFormal/MigrationResume.lean` and `MigrationFinalize.lean`."""
from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence


def still_to_do(order: Sequence[str], done: Collection[str]) -> list[str]:
    """The planned revisions that are not imported yet, in the planned order."""
    return [revision for revision in order if revision not in done]


def to_write(refs: Mapping[str, str], moves: Sequence[tuple[str, str]]) -> list[tuple[str, str]]:
    """Of the planned `(ref, commit)` moves, the ones `refs` does not hold yet. Each ref is named once."""
    return [(ref, commit) for ref, commit in moves if refs.get(ref) != commit]
