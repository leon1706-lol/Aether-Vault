"""The 1.16 name of `av init` (area `vault`) and `av update` (area `system`)."""
from av_areas.system.command.update import update
from av_areas.vault.command.init import (_handle_init_protection_choice, _lite_init_done, _reconnect_existing_repo,
                                         init)
from av_cli.local_server import generate_and_apply_token as _generate_and_apply_token
from av_engine.repo import _init_repo_structure

from . import __version__

__all__ = ["__version__", "_generate_and_apply_token", "_handle_init_protection_choice", "_init_repo_structure",
           "_lite_init_done", "_reconnect_existing_repo", "init", "update"]
