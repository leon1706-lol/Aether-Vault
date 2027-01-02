"""The sweep operations: checks around `sweeps`, which holds the spec, the trials and the sweep files."""
from __future__ import annotations

from av_core.errors import AVError

from .. import contracts
from . import sweeps


def _guarded(function, *args, **kwargs):
    try:
        return function(*args, **kwargs)
    except (sweeps.SweepError, OSError) as error:
        raise AVError("validation", str(error)) from None


def create(request: contracts.CreateSweep, context) -> dict:
    spec = _guarded(sweeps.validate_spec, request.spec)
    created = _guarded(sweeps.create_sweep, context.root, request.name, spec, random_k=request.random_k,
                       seed=request.seed)
    return {"id": created["id"], "name": request.name, "mode": created["mode"], "trials": len(created["trials"]),
            "seed": request.seed}


def run(request: contracts.RunSweep, context) -> dict:
    found = _guarded(sweeps.load_sweep, context.root, request.sweep_id)
    return _guarded(sweeps.run_sweep, context.root, found, parallel=request.parallel, use_sandbox=request.sandbox,
                    dry_run=request.dry_run, timeout=request.timeout, only_pending=request.only_pending)


def listing(request: contracts.Nothing, context) -> dict:
    return {"sweeps": sweeps.list_sweeps(context.root)}


def show(request: contracts.OneSweep, context) -> dict:
    return _guarded(sweeps.load_sweep, context.root, request.sweep_id)


def best(request: contracts.BestTrial, context) -> dict:
    found = _guarded(sweeps.load_sweep, context.root, request.sweep_id)
    metric = request.metric or found["spec"]["metric"]
    trial = sweeps.best_trial(found, request.metric, request.direction)
    if trial is None:
        raise AVError("validation", f"no completed trial of {found['id']} has a numeric '{metric}' metric")
    return {"sweep": found["id"], "metric": metric, "trial": trial}
