"""The module list: what each needs, offers, starts and checks. Core, I/O and Security are required; the rest can really be off.

Only modules listed here are loaded. See docs/driver/development/module-development.md."""
from __future__ import annotations

from dataclasses import dataclass
from importlib import import_module
from typing import Any


def _load(target: str) -> Any:
    place, _, name = target.partition(":")
    return getattr(import_module(f"av_driver.{place}"), name)


@dataclass(frozen=True)
class Module:
    name: str
    title: str
    requires: tuple[str, ...]
    required: bool
    default: bool
    capabilities: tuple[str, ...]
    service: str = ""  # "place:Class" with tick() and stop(), for a module that works in the background
    probe: str = ""  # "place:function" giving what is wrong with the module, in plain words

    @property
    def version(self) -> str:
        """Modules ship with the Driver and have its version."""
        from av_driver import driver_version

        return driver_version()

    def start(self) -> Any:
        """The module's background part for the runtime, or None. It does nothing until it is ticked."""
        return _load(self.service)() if self.service else None

    def stop(self, started: Any) -> None:
        if started is not None:
            started.stop()

    def health(self) -> list[str]:
        return _load(self.probe)() if self.probe else []


MODULES: dict[str, Module] = {m.name: m for m in (
    Module("core", "Core: lifecycle, configuration, health", (), True, True, ("lifecycle", "ipc", "configuration", "doctor")),
    Module("io", "I/O: scheduler, transfers, bandwidth", ("core",), True, True, ("transfers", "range reads", "bandwidth limits")),
    Module("security", "Security: identity, grants, audit", ("core",), True, True, ("grants", "access rules", "audit")),
    Module("cache", "Cache: verified local copies", ("core", "io", "security"), False, True, ("verified cache", "pins", "quotas"),
           probe="core.health:cache"),
    Module("data", "Data: safetensors, checkpoints, chunks", ("core", "io"), False, True, ("safetensors", "gguf", "checkpoints")),
    Module("fs", "AVFS: mount a version as a folder", ("core", "io", "security"), False, False, ("mount", "overlay"),
           probe="core.health:filesystem"),
    Module("compute", "Compute: CPU tuning and pools", ("core",), False, False, ("tuning", "placement")),
    Module("accel", "Accelerator: graphics cards", ("core", "io", "data"), False, False, ("gpu loading", "gpu saving"),
           probe="core.health:graphics"),
    Module("container", "Container: Docker, Podman, Kubernetes", ("core", "io", "security", "fs"), False, False,
           ("containers", "kubernetes"), probe="core.health:containers"),
    Module("peer", "Peer: share verified pieces with your own computers", ("core", "io", "security"), False, False,
           ("pairing", "sharing"), service="peer.host:Host"),
    Module("fabric", "Fabric: one cache across a group of computers", ("core", "io", "security", "cache", "peer"), False, False,
           ("group cache",), service="fabric.service:Host"),
    Module("writeback", "Write-back: saved files reach the registry by themselves", ("core", "io", "security", "fs"), False, False,
           ("write-back mounts",)),
    Module("lake", "Data folders: mount storage that is not in a repository", ("core", "io", "security", "cache", "fs"), False, False,
           ("data folder mounts",)),
    Module("kernel", "Kernel path: complete files read straight from disk", ("core", "security", "fs"), False, False,
           ("kernel reads",), probe="core.health:kernel"),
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


def require(names: list[str], enabled: list[str]) -> None:
    from av_driver.errors import DriverError

    for name in names:
        if name not in enabled:
            raise DriverError("module_disabled", f"the {name} module is not enabled. Enable it with: av driver enable {name}")


def dependents(name: str, enabled: list[str]) -> list[str]:
    """Enabled modules that need `name`."""
    return [other for other in enabled if other != name and name in MODULES[other].requires]
