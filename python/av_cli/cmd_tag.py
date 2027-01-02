"""The 1.16 name of `av tag`; it lives in the area `vault`."""
from av_areas.vault.command.tag import tag
from av_areas.vault.service.tags import signature_status as _signature_status

__all__ = ["_signature_status", "tag"]
