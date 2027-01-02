"""The 1.16 name of `av hardware` and `av migrate`; they live in the areas `system` and `integrations`."""
from av_areas.integrations.command.migrate import migrate
from av_areas.system.command.machine import hardware

__all__ = ["hardware", "migrate"]
