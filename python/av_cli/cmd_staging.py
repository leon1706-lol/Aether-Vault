"""The 1.16 name of `av config`, `add`, `rm`, `file`, `unstage` and `status`; they live in the area `vault`."""
from av_areas.vault.command.config import config, file
from av_areas.vault.command.staging import add, rm, status, unstage
from av_areas.vault.service.staging import _ordered_map

__all__ = ["_ordered_map", "add", "config", "file", "rm", "status", "unstage"]
