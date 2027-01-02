"""The agents that may use mounts, their rules, and the named workloads of this computer."""
from __future__ import annotations

from .. import contracts
from .driver_common import api


def _access(context):
    api(context)
    from av_driver.security import access

    return access


def _workloads(context):
    api(context)
    from av_driver.core import workloads

    return workloads


def create_agent(request: contracts.NewAgent, context) -> dict:
    return _access(context).create(request.name, request.expires_days, request.improver)


def agents(request: contracts.Nothing, context) -> dict:
    return {"agents": _access(context).listing()}


def revoke_agent(request: contracts.DriverNamed, context) -> dict:
    _access(context).revoke(request.name)
    return {"name": request.name}


def set_rule(request: contracts.AccessRule, context) -> dict:
    return _access(context).set_rule(request.agent, request.mount, request.allow, request.mode)


def rules(request: contracts.Nothing, context) -> dict:
    return {"rules": _access(context).rules()}


def register(request: contracts.WorkloadLimits, context) -> dict:
    return _workloads(context).register(request.name, bandwidth_mbps=request.bandwidth_mbps,
                                        cache_gb=request.cache_gb, pattern=request.pattern)


def workloads(request: contracts.Nothing, context) -> dict:
    return {"workloads": _workloads(context).listing()}


def show_workload(request: contracts.DriverNamed, context) -> dict:
    return _workloads(context).get(request.name)


def set_limits(request: contracts.WorkloadLimits, context) -> dict:
    return _workloads(context).set_limits(request.name, bandwidth_mbps=request.bandwidth_mbps,
                                          cache_gb=request.cache_gb, pattern=request.pattern)


def train(request: contracts.WorkloadTraining, context) -> dict:
    """Keeps how the workload reads while training; with a target, also tells that running mount."""
    store = _workloads(context)
    limits = {"pattern": request.pattern, "seed": request.seed, "shards": request.shards}
    if request.name not in store.load():
        row = store.register(request.name, **limits)
    else:
        current = store.get(request.name)
        current.pop("name")
        row = store.register(request.name, **{**current, **{k: v for k, v in limits.items() if v is not None}})
    if request.target:
        api(context).hint(request.target, request.pattern, request.shards)
    return row


def remove_workload(request: contracts.DriverNamed, context) -> dict:
    _workloads(context).remove(request.name)
    return {"name": request.name}
