"""One call for the moment something went wrong: freeze, go back to the last good improver and, if asked, also to
the earlier policy pack and model."""
from __future__ import annotations

from av_areas.evaluation.service import packs
from av_areas.vault.service.rewind import move_branch
from av_core.errors import AVError
from av_engine.callsite import repository

from .. import contracts
from . import freeze, promotion


def rollback(request: contracts.Incident, context) -> dict:
    root = repository(context)
    if request.model_to and not request.everything:
        raise AVError("validation", "--model-to needs --all.")
    freeze.set_state(contracts.SetFreeze(True, request.reason), context)
    done = {"frozen": True, "rollback": promotion.rollback(contracts.Rollback(), context)}
    if request.everything:
        done["policy_pack"] = packs.restore_previous(context)
        done["model"] = None
        if request.model_to:
            branch, old, new = move_branch(root, request.model_to, "mixed", False)  # the index, never the files
            done["model"] = {"branch": branch, "from": old, "to": new}
    return done
