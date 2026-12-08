"""av physics (V1.8.0): validate surrogates against reference data, check physical invariants, score
uncertainty. `--record` commits the numbers as `physics.<name>.<measure>` metrics, so
`av policy set main physics.p.rel_l2 "<" --threshold 0.05` gates promotion on them."""
import json

from .core import *  # noqa: F401,F403 -- shared prelude (stdlib + helpers)
from .core import current_output_mode, emit_json


def _science(call):
    """Run `call`; a bad input file, spec or missing extra becomes a `validation` failure."""
    from .sci.formats import SciError

    try:
        return call()
    except SciError as error:
        fail(None, "validation", str(error))
    except OSError as error:
        fail(None, "validation", str(error))


def _record(kind: str, report: dict, metrics: dict, report_path: str) -> str | None:
    """Write the report inside the repo and commit it with the metrics (the one commit seam)."""
    from .recording import record_report

    return _science(lambda: record_report(ensure_repo(), report, metrics, report_path, f"physics {kind}",
                                          (f"physics:{kind}",)))


def _fields(raw: str | None) -> list[str] | None:
    return [f.strip() for f in raw.split(",") if f.strip()] if raw else None


@click.group()
def physics() -> None:
    """Physics-ML tooling: surrogate validation, conservation/PINN checks, uncertainty scoring."""


@physics.command("validate")
@click.option("--pred", required=True, type=click.Path(exists=True, dir_okay=False), help="Prediction file (npz/h5/nc/...).")
@click.option("--ref", required=True, type=click.Path(exists=True, dir_okay=False), help="Reference file (CFD, simulation, measurement).")
@click.option("--fields", default=None, help="Comma-separated array names (default: every name in both files).")
@click.option("--rtol", type=float, default=1e-3, show_default=True)
@click.option("--atol", type=float, default=0.0, show_default=True)
@click.option("--norm", "norm", type=click.Choice(["l2", "linf", "rel_l2", "rmse", "all"]), default="rel_l2", show_default=True)
@click.option("--mask", default=None, help="Name of a boolean array (in --ref, else --pred) selecting the points that count.")
@click.option("--device", type=click.Choice(["cpu", "cuda", "auto"]), default=None, help="Where the element-wise work runs (default: the active profile's device).")
@click.option("--record", is_flag=True, help="Commit the numbers as physics.<field>.<norm> metrics (policy-gateable).")
@click.option("--report", "report_path", default="physics/validation-report.json", show_default=True, help="With --record: where the report is written.")
@click.option("--strict", is_flag=True, help="Exit 15 when any field is outside rtol/atol.")
def physics_validate(pred: str, ref: str, fields: str | None, rtol: float, atol: float, norm: str, mask: str | None,
                     device: str | None, record: bool, report_path: str, strict: bool) -> None:
    """Compare a surrogate's output to reference data, field by field."""
    from .domains import physics as domain
    from .sci import device as sci_device

    norms = list(domain.NORMS) if norm == "all" else [norm]
    report = _science(lambda: domain.validate(pred, ref, fields=_fields(fields), rtol=rtol, atol=atol, norms=norms,
                                              mask=mask, device=sci_device.resolve(device)))
    metrics = domain.metrics_from_validate(report)
    if record:
        report["committed"] = _record("validate", report, metrics, report_path)
    report["metrics"] = metrics
    bad = [r["field"] for r in report["fields"] if r.get("same_shape") is False or (strict and not r.get("allclose"))]
    if bad:
        fail(None, "validation", f"{'shape mismatch' if not strict else 'outside tolerance'}: {', '.join(bad)}", data=report)
    if current_output_mode() == "json":
        emit_json(None, "physics validate", data=report)
        return
    for row in report["fields"]:
        values = "  ".join(f"{n} {row[n]:.4g}" for n in norms if row.get(n) is not None)
        click.echo(f"  {row['field']:<24} {values}  {'within tol' if row['allclose'] else 'outside tol'}")
    if record:
        click.secho("Recorded " + (f"as commit {report['committed'][:7]}" if report["committed"] else "(nothing changed)"), fg="green")


@physics.command("check")
@click.argument("arrays_file", type=click.Path(exists=True, dir_okay=False))
@click.option("--spec", "spec_path", required=True, type=click.Path(exists=True, dir_okay=False),
              help="JSON/YAML with `checks:` — finite, positive, bounds, monotone, sum, residual rules.")
@click.option("--record", is_flag=True, help="Commit the measured values as physics.check.* metrics.")
@click.option("--report", "report_path", default="physics/check-report.json", show_default=True)
def physics_check(arrays_file: str, spec_path: str, record: bool, report_path: str) -> None:
    """Check physical invariants (conservation, bounds, PDE residual) of a result file; exit 15 on a failure."""
    from .domains import physics as domain

    def run():
        return domain.run_checks(arrays_file, domain.load_spec(spec_path), Path(spec_path).resolve().parent)

    report = _science(run)
    metrics = domain.metrics_from_checks(report)
    if record:
        report["committed"] = _record("check", report, metrics, report_path)
    report["metrics"] = metrics
    if not report["ok"]:
        names = ", ".join(r["name"] for r in report["checks"] if not r["ok"])
        fail(None, "validation", f"{report['failed']} of {len(report['checks'])} check(s) failed: {names}", data=report)
    if current_output_mode() == "json":
        emit_json(None, "physics check", data=report)
        return
    for row in report["checks"]:
        click.echo(f"  {'ok  ' if row['ok'] else 'FAIL'} {row['name']}: {row.get('detail') or row.get('error')}")


@physics.command("uq")
@click.option("--samples", required=True, type=click.Path(exists=True, dir_okay=False), help="Ensemble/MC samples: arrays shaped (members, ...).")
@click.option("--truth", required=True, type=click.Path(exists=True, dir_okay=False), help="Ground truth: the same arrays without the member axis.")
@click.option("--fields", default=None, help="Comma-separated array names (default: shared names).")
@click.option("--level", type=float, default=0.9, show_default=True, help="Central interval level to score.")
@click.option("--record", is_flag=True, help="Commit coverage/width/CRPS as physics.<field>.* metrics.")
@click.option("--report", "report_path", default="physics/uq-report.json", show_default=True)
def physics_uq(samples: str, truth: str, fields: str | None, level: float, record: bool, report_path: str) -> None:
    """Interval coverage, mean width, ensemble CRPS and calibration points for an uncertainty estimate."""
    from .domains import physics as domain

    report = _science(lambda: domain.uq(samples, truth, level=level, fields=_fields(fields)))
    metrics = domain.metrics_from_uq(report)
    if record:
        report["committed"] = _record("uq", report, metrics, report_path)
    report["metrics"] = metrics
    if current_output_mode() == "json":
        emit_json(None, "physics uq", data=report)
        return
    for row in report["fields"]:
        click.echo(f"  {row['field']:<20} coverage {row['coverage']:.3f} (target {level})  width {row['mean_width']:.4g}  crps {row['crps']:.4g}")
