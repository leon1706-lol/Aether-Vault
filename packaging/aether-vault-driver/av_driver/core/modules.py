"""The module list and what each needs. Core, I/O and Security are required; the rest can really be off."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Module:
    name: str
    title: str
    requires: tuple[str, ...]
    required: bool
    default: bool


MODULES: dict[str, Module] = {m.name: m for m in (
    Module("core", "Core: lifecycle, configuration, health", (), True, True),
    Module("io", "I/O: scheduler, transfers, bandwidth", ("core",), True, True),
    Module("security", "Security: identity, grants, audit", ("core",), True, True),
    Module("cache", "Cache: verified local copies", ("core", "io", "security"), False, True),
    Module("data", "Data: safetensors, checkpoints, chunks", ("core", "io"), False, True),
    Module("fs", "AVFS: mount a version as a folder", ("core", "io", "security"), False, False),
    Module("compute", "Compute: CPU tuning and pools", ("core",), False, False),
    Module("accel", "Accelerator: graphics cards", ("core", "io", "data"), False, False),
    Module("container", "Container: Docker, Podman, Kubernetes", ("core", "io", "security", "fs"), False, False),
    Module("peer", "Peer: share verified pieces with your own computers", ("core", "io", "security"), False, False),
    Module("fabric", "Fabric: one cache across a group of computers", ("core", "io", "security", "cache", "peer"), False, False),
)}
DEFAULT_ENABLED = tuple(name for name, m in MODULES.items() if m.default)


def closure(names: list[str]) -> list[str]:
    """`names` plus everything they need, in catalogue order. Raises KeyError for an unknown name."""
    wanted: set[str] = set()

    def add(name: str) -> None:
        if name not in wanted:
            wanted.add(name)
            for needed in MODULES[name].requires:
                add(needed)

    for name in names:
        add(name)
    return [name for name in MODULES if name in wanted]


def dependents(name: str, enabled: list[str]) -> list[str]:
    """Enabled modules that need `name`."""
    return [other for other in enabled if other != name and name in MODULES[other].requires]
