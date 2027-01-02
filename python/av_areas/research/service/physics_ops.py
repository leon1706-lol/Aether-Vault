"""Physics-ML operations: a surrogate against its reference, physical invariants and uncertainty estimates."""
from __future__ import annotations

from pathlib import Path

from av_core.errors import AVError
from av_engine.sci import device as sci_device

from .. import contracts
from . import physics
from .inputs import fields_of, reading, record


def validate(request: contracts.ValidateSurrogate, context) -> dict:
    norms = list(physics.NORMS) if request.norm == "all" else [request.norm]
    with reading():
        report = physics.validate(request.pred, request.ref, fields=fields_of(request.fields), rtol=request.rtol,
                                  atol=request.atol, norms=norms, mask=request.mask,
                                  device=sci_device.resolve(request.device))
    metrics = physics.metrics_from_validate(report)
    if request.record:
        report["committed"] = record(context, "physics", "validate", report, metrics, request.report_path)
    report["metrics"] = metrics
    bad = [r["field"] for r in report["fields"]
           if r.get("same_shape") is False or (request.strict and not r.get("allclose"))]
    if bad:
        why = "shape mismatch" if not request.strict else "outside tolerance"
        raise AVError("validation", f"{why}: {', '.join(bad)}", report)
    return report


def check(request: contracts.CheckInvariants, context) -> dict:
    with reading():
        report = physics.run_checks(request.arrays_file, physics.load_spec(request.spec_path),
                                    Path(request.spec_path).resolve().parent)
    metrics = physics.metrics_from_checks(report)
    if request.record:
        report["committed"] = record(context, "physics", "check", report, metrics, request.report_path)
    report["metrics"] = metrics
    if not report["ok"]:
        names = ", ".join(r["name"] for r in report["checks"] if not r["ok"])
        raise AVError("validation", f"{report['failed']} of {len(report['checks'])} check(s) failed: {names}", report)
    return report


def uncertainty(request: contracts.ScoreUncertainty, context) -> dict:
    with reading():
        report = physics.uq(request.samples, request.truth, level=request.level, fields=fields_of(request.fields))
    metrics = physics.metrics_from_uq(report)
    if request.record:
        report["committed"] = record(context, "physics", "uq", report, metrics, request.report_path)
    report["metrics"] = metrics
    return report
