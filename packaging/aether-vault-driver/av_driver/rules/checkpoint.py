"""Which files of a checkpoint folder are committed now. Modelled in `formal/AetherVaultFormal/DriverCheckpoint.lean`."""
from __future__ import annotations


def is_temporary(name: str) -> bool:
    """A name a program uses while it is still writing."""
    lowered = name.lower()
    return name.startswith(".") or name.endswith("~") or lowered.endswith((".tmp", ".temp", ".partial", ".part", ".swp", ".crdownload"))


def is_ready(open_files: int, quiet_seconds: float, settle: float, temporary: bool, valid: bool) -> bool:
    return open_files == 0 and quiet_seconds >= settle and not temporary and valid


def choose(files: dict[str, tuple[bool, bool]], groups: list[list[str]]) -> list[str]:
    """`files` maps a path to (ready, new: this version is not committed yet). Paths of one group (the shards of one model and
    their index) go together: only when every member is there and ready. Returns the new paths to commit now."""
    grouped = {path for group in groups for path in group}
    units = [list(group) for group in groups] + [[path] for path in files if path not in grouped]
    chosen: set[str] = set()
    for unit in units:
        if all(path in files and files[path][0] for path in unit):
            chosen.update(path for path in unit if files[path][1])
    return sorted(chosen)
