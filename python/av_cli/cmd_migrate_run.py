"""Moved to `av_areas.integrations.command.migrate_run`. This name stays so that code written for 1.16 keeps working."""
import sys

from av_areas.integrations.command import migrate_run as _moved

sys.modules[__name__] = _moved
