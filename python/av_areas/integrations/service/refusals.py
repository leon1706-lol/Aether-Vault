"""What the migration engine, the adapters and the plugin store raise, as the documented codes."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from av_core.errors import AVError
from av_integrations.migration.state import MigrationError
from av_integrations.plugins import PluginRefused
from av_plugin_sdk.errors import PluginError


def guarded(work: Callable[[], Any]) -> Any:
    try:
        return work()
    except PluginRefused as error:
        raise AVError("plugin_refused", f"{error.message} {error.next_step}".strip(), {"reason": error.reason}) from error
    except MigrationError as error:
        raise AVError("validation", str(error)) from error
    except PluginError as error:
        raise AVError("validation", f"{error.message} {error.next_step}".strip()) from error
    except (ValueError, OSError) as error:
        raise AVError("validation", str(error)) from error
