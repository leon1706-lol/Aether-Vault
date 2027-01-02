"""`av driver`: the optional AV Driver. One file per group of commands; importing them here adds them to the group.

All click definitions live here so that help, docs and the CLI manifest are the same with or without the Driver
installed; the logic is imported lazily from `av_driver`."""
from av_cli.driver_frame import driver_installed, forget_cached_rights, require_driver

from . import access, base, cache, containers, integration, jobs, peers, registry, serve
from .group import driver

__all__ = ["access", "base", "cache", "containers", "driver", "driver_installed", "forget_cached_rights", "integration",
           "jobs", "peers", "registry", "require_driver", "serve"]
