"""`av_server.server:app`, and every name this module has held. The code is in `app.py`, `routes/` and `services/`.

Reading a name here reads it from its part, and setting one sets it in every part that has it, so settings changed at run
time and test patches reach the code that uses them."""
from __future__ import annotations

import sys
import types

from . import app as _app
from .services import settings as _services_settings
from .services import background as _services_background
from .services import quota as _services_quota
from .services import auth as _services_auth
from .services import store as _services_store
from .services import limits as _services_limits
from .services import trees as _services_trees
from .routes import system as _routes_system
from av_areas.vault.server import objects as _routes_objects
from av_areas.vault.server import commits as _routes_commits
from av_areas.vault.server import repository as _routes_repository
from .services import events as _services_events
from .routes import events as _routes_events
from av_areas.runs.server import routes as _routes_runs
from av_areas.agents.server.routes import control as _routes_control
from av_areas.agents.server.routes import improvers as _routes_improvers
from av_areas.agents.server.routes import knowledge as _routes_knowledge
from av_areas.evaluation.server import routes as _routes_evaluation
from av_areas.evaluation.server import service as _services_evaluation
from av_areas.sandbox.server import routes as _routes_sandbox
from av_areas.research.server import routes as _routes_research
from av_areas.governance.server.routes import audit as _routes_audit_log
from av_areas.integrations.server.routes import webhooks as _routes_webhooks
from av_areas.accounts.server import tenants as _routes_tenants
from av_areas.accounts.server import users as _routes_users
from av_areas.accounts.server import sso_providers as _routes_sso_providers
from .services import cursors as _services_cursors
from av_areas.runs.server import service as _services_runs
from .services import idle as _services_idle

_PARTS = (_app, _services_settings, _services_background, _services_quota, _services_auth, _services_store, _services_limits, _services_trees, _routes_system, _routes_objects, _routes_commits, _routes_repository, _services_events, _routes_events, _routes_runs, _routes_improvers, _routes_control, _routes_evaluation, _services_evaluation, _routes_knowledge, _routes_sandbox, _routes_research, _routes_audit_log, _routes_webhooks, _routes_tenants, _routes_users, _routes_sso_providers, _services_cursors, _services_runs, _services_idle)
_OWNERS: dict[str, list] = {}
_ORIGINALS: dict[str, object] = {}
for _part in _PARTS:
    for _name in vars(_part):
        if not _name.startswith("__"):
            _OWNERS.setdefault(_name, []).append(_part)


class _Server(types.ModuleType):
    """A name set here also lands in the module's own `__dict__`, which marks it as changed; deleting it puts the
    original back (that is how pytest undoes a patch of a name it did not find in `__dict__`)."""

    def __getattribute__(self, name: str):
        if name in _OWNERS:
            return getattr(_OWNERS[name][0], name)
        return super().__getattribute__(name)

    def __setattr__(self, name: str, value) -> None:
        if name in _OWNERS:
            _ORIGINALS.setdefault(name, getattr(_OWNERS[name][0], name))
            for part in _OWNERS[name]:
                setattr(part, name, value)
        super().__setattr__(name, value)

    def __delattr__(self, name: str) -> None:
        super().__delattr__(name)
        if name in _ORIGINALS:
            original = _ORIGINALS.pop(name)
            for part in _OWNERS[name]:
                setattr(part, name, original)

    def __dir__(self):
        return sorted({*self.__dict__, *_OWNERS})


sys.modules[__name__].__class__ = _Server
