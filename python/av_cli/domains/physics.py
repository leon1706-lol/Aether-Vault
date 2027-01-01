"""Surrogate validation, physical-invariant checks and uncertainty scoring for ML-for-physics
work (V1.8.0). Everything returns plain data; `record_metrics` flattens it to the
`physics.<name>.<measure>` metrics a promotion policy can gate on."""
from __future__ import annotations

import importlib
import json
import math
import sys
from pathlib import Path

from av_engine.sci import arrays as sci_arrays
from av_engine.sci import formats
from av_engine.sci.formats import SciError

NORMS = ("l2", "linf", "rel_l2", "rmse")


def _np():
    try:
        import numpy as np
    except ImportError:
        raise formats.MissingExtra("numpy", "physics", "physics checks") from None
    return np


def load_spec(path: str) -> dict:
    text = Path(path).read_text(encoding="utf-8")
    if path.lower().endswith((".yaml", ".yml")):
        try:
            import yaml
        except ImportError:
            raise SciError("YAML specs need PyYAML: pip install aether-vault[physics]") from None
        spec = yaml.safe_load(text)
    else:
        try:
            spec = json.loads(text)
        except ValueError as error:
            raise SciError(f"{path} is not valid JSON: {error}") from None
    if not isinstance(spec, dict) or not isinstance(spec.get("checks"), list) or not spec["checks"]:
        raise SciError(f"{path} must be an object with a non-empty 'checks' list")
    return spec


# --- validate -------------------------------------------------------------------------

def validate(pred_path: str, ref_path: str, *, fields: list[str] | None, rtol: float, atol: float,
             norms: list[str], mask: str | None, device: str) -> dict:
    """Per-field error of a prediction against a reference (CFD, simulation or test data)."""
    np = _np()
    with formats.open_container(pred_path) as pred, formats.open_container(ref_path) as ref:
        common = [n for n in ref.arrays if n in pred.arrays]
        chosen = fields or common
        missing = [f for f in chosen if f not in pred.arrays or f not in ref.arrays]
        if missing:
            raise SciError(f"field(s) not in both files: {', '.join(missing)} (shared: {', '.join(common) or 'none'})")
        if not chosen:
            raise SciError("the two files share no array names; pass --fields or rename the arrays")
        keep = None
        if mask:
            source = ref if mask in ref.arrays else pred if mask in pred.arrays else None
            if source is None:
                raise SciError(f"mask array '{mask}' is in neither file")
            keep = np.asarray(source.arrays[mask].read()).astype(bool).ravel()
        rows = []
        for name in chosen:
            a, b = pred.arrays[name], ref.arrays[name]
            if a.shape != b.shape:
                rows.append({"field": name, "same_shape": False, "shape_pred": list(a.shape), "shape_ref": list(b.shape), "ok": False})
                continue
            left, right = (a, b) if keep is None else (_masked(a, keep), _masked(b, keep))
            result = sci_arrays.compare(left, right, rtol=rtol, atol=atol, device=device)
            n = result["elements"]
            values = {"l2": result["l2_diff"], "linf": result["max_abs"], "rel_l2": result["rel_l2"],
                      "rmse": result["l2_diff"] / math.sqrt(n) if n else 0.0}
            rows.append({"field": name, "same_shape": True, "elements": n, "allclose": result["allclose"],
                         "nan_mismatch": result["nan_mismatch"], "units": a.units if hasattr(a, "units") else None,
                         **{k: values[k] for k in norms}, "ok": True})
    return {"pred": pred_path, "ref": ref_path, "rtol": rtol, "atol": atol, "norms": norms, "masked": bool(mask),
            "device": device, "fields": rows}


def _masked(ref, keep):
    data = _np().asarray(ref.read()).ravel()
    if data.shape[0] != keep.shape[0]:
        raise SciError(f"mask has {keep.shape[0]} elements but {ref.name} has {data.shape[0]}")
    return data[keep]


# --- invariants -------------------------------------------------------------------------

def _read(box, name: str):
    if name not in box.arrays:
        raise SciError(f"array '{name}' not in the file (has: {', '.join(list(box.arrays)[:10])})")
    return _np().asarray(box.arrays[name].read(), dtype="float64")


def _rule_name(rule: dict) -> str:
    return rule.get("name") or f"{rule.get('type')}:{rule.get('field') or rule.get('function')}"


def run_checks(path: str, spec: dict, spec_dir: Path | None = None) -> dict:
    np = _np()
    results = []
    with formats.open_container(path) as box:
        for rule in spec["checks"]:
            name, kind = _rule_name(rule), rule.get("type")
            try:
                results.append({"name": name, "type": kind, **_apply_rule(np, box, rule, spec_dir)})
            except SciError as error:
                results.append({"name": name, "type": kind, "ok": False, "error": str(error)})
    failed = [r for r in results if not r["ok"]]
    return {"path": path, "checks": results, "passed": len(results) - len(failed), "failed": len(failed), "ok": not failed}


def _apply_rule(np, box, rule: dict, spec_dir: Path | None) -> dict:
    kind = rule.get("type")
    if kind == "residual":
        return _residual(np, box, rule, spec_dir)
    field = rule.get("field")
    if not field:
        raise SciError(f"rule '{kind}' needs a 'field'")
    data = _read(box, field)
    if kind == "finite":
        bad = int(data.size - np.isfinite(data).sum())
        return {"ok": bad == 0, "value": bad, "detail": f"{bad} non-finite value(s)"}
    if kind == "positive":
        bad = int((~(data > 0)).sum())
        return {"ok": bad == 0, "value": bad, "detail": f"{bad} value(s) not > 0 (min {float(np.nanmin(data)):.6g})"}
    if kind == "bounds":
        lo, hi = rule.get("min", -math.inf), rule.get("max", math.inf)
        bad = int(((data < lo) | (data > hi)).sum())
        return {"ok": bad == 0, "value": bad, "detail": f"{bad} value(s) outside [{lo}, {hi}] (range {float(np.nanmin(data)):.6g}..{float(np.nanmax(data)):.6g})"}
    if kind == "monotone":
        step = np.diff(data, axis=rule.get("axis", 0))
        if rule.get("direction", "increasing") == "decreasing":
            step = -step
        bad = int((step <= 0).sum() if rule.get("strict") else (step < 0).sum())
        return {"ok": bad == 0, "value": bad, "detail": f"{bad} step(s) against the {rule.get('direction', 'increasing')} direction"}
    if kind == "sum":
        axis = rule.get("axis")
        lhs = np.sum(data, axis=axis)
        if "vs" in rule:
            rhs = np.sum(_read(box, rule["vs"]), axis=axis)
        elif "equals" in rule:
            rhs = np.asarray(rule["equals"], dtype="float64")
        else:
            raise SciError("a 'sum' rule needs 'vs' (another field) or 'equals' (a number)")
        rtol, atol = rule.get("rtol", 1e-6), rule.get("atol", 0.0)
        if np.shape(lhs) != np.shape(rhs):
            raise SciError(f"sum shapes differ: {np.shape(lhs)} vs {np.shape(rhs)}")
        err = float(np.max(np.abs(lhs - rhs) / np.maximum(np.abs(rhs), np.finfo("float64").tiny))) if np.size(lhs) else 0.0
        return {"ok": bool(np.allclose(lhs, rhs, rtol=rtol, atol=atol)), "value": err,
                "detail": f"max relative imbalance {err:.3g} (rtol {rtol})"}
    raise SciError(f"unknown rule type '{kind}' (finite, positive, bounds, monotone, sum, residual)")


def _residual(np, box, rule: dict, spec_dir: Path | None) -> dict:
    target = rule.get("function")
    if not isinstance(target, str) or ":" not in target:
        raise SciError("a 'residual' rule needs function: 'module:callable'")
    module_name, _, attr = target.partition(":")
    added = [str(p) for p in (Path.cwd(), spec_dir) if p and str(p) not in sys.path]
    sys.path[:0] = added
    try:
        func = getattr(importlib.import_module(module_name), attr)
    except (ImportError, AttributeError) as error:
        raise SciError(f"cannot load residual function {target}: {error}") from None
    finally:
        for p in added:
            if p in sys.path:
                sys.path.remove(p)
    fields = rule.get("fields") or list(box.arrays)
    try:
        residual = np.asarray(func({n: _read(box, n) for n in fields}), dtype="float64")
    except SciError:
        raise
    except Exception as error:  # the user's PDE code: report, never crash the check run
        raise SciError(f"residual function {target} raised {type(error).__name__}: {error}") from None
    if not np.isfinite(residual).all():
        return {"ok": False, "value": None, "l2": None, "linf": None, "detail": "residual has non-finite values"}
    l2, linf = float(np.sqrt(np.mean(residual ** 2))), float(np.max(np.abs(residual))) if residual.size else 0.0
    norm, tol = rule.get("norm", "l2"), rule.get("tol", 1e-6)
    measured = linf if norm == "linf" else l2
    return {"ok": measured <= tol, "value": measured, "l2": l2, "linf": linf,
            "detail": f"residual {norm} {measured:.4g} (tol {tol})"}


# --- uncertainty ------------------------------------------------------------------------

def uq(samples_path: str, truth_path: str, *, level: float, fields: list[str] | None) -> dict:
    """Interval coverage, mean width, ensemble CRPS and calibration points per field. Samples are
    (members, ...) arrays; truth has the member axis removed."""
    np = _np()
    if not 0 < level < 1:
        raise SciError("--level must be between 0 and 1")
    rows = []
    with formats.open_container(samples_path) as ens, formats.open_container(truth_path) as truth:
        chosen = fields or [n for n in ens.arrays if n in truth.arrays]
        if not chosen:
            raise SciError("samples and truth share no array names; pass --fields")
        for name in chosen:
            if name not in ens.arrays or name not in truth.arrays:
                raise SciError(f"field '{name}' must be in both the samples and the truth file")
            x, y = _read(ens, name), _read(truth, name)
            if x.ndim < 1 or x.shape[0] < 2:
                raise SciError(f"{name}: need at least 2 ensemble members along axis 0")
            if x.shape[1:] != y.shape:
                raise SciError(f"{name}: samples {x.shape} vs truth {y.shape} (samples must be members x truth shape)")
            members = x.shape[0]
            lo, hi = np.quantile(x, (1 - level) / 2, axis=0), np.quantile(x, (1 + level) / 2, axis=0)
            ordered = np.sort(x, axis=0)
            weights = (2 * np.arange(1, members + 1) - members - 1).reshape((members,) + (1,) * y.ndim)
            spread = (2.0 * np.sum(weights * ordered, axis=0)) / (members ** 2)   # mean |Xi - Xj| over all pairs
            crps = np.mean(np.abs(x - y), axis=0) - 0.5 * spread
            curve = [(l, float(np.mean((y >= np.quantile(x, (1 - l) / 2, axis=0)) & (y <= np.quantile(x, (1 + l) / 2, axis=0)))))
                     for l in sorted({round(0.1 * k, 2) for k in range(1, 10)} | {level})]
            coverage = float(np.mean((y >= lo) & (y <= hi)))
            rows.append({"field": name, "members": members, "level": level, "coverage": coverage,
                         "coverage_error": abs(coverage - level), "mean_width": float(np.mean(hi - lo)),
                         "crps": float(np.mean(crps)), "calibration": [{"nominal": n, "observed": o} for n, o in curve]})
    return {"samples": samples_path, "truth": truth_path, "level": level, "fields": rows}


# --- recording --------------------------------------------------------------------------

def metrics_from_validate(report: dict) -> dict:
    out: dict = {}
    for row in report["fields"]:
        if row.get("same_shape") is False:
            continue
        for norm in report["norms"]:
            if row.get(norm) is not None:
                out[f"physics.{row['field']}.{norm}"] = row[norm]
        if row.get("allclose") is not None:
            out[f"physics.{row['field']}.allclose"] = 1 if row["allclose"] else 0
    return out


def metrics_from_checks(report: dict) -> dict:
    out: dict = {"physics.checks.passed": report["passed"], "physics.checks.failed": report["failed"]}
    for row in report["checks"]:
        if isinstance(row.get("value"), (int, float)) and math.isfinite(row["value"]):
            out[f"physics.check.{row['name']}"] = row["value"]
        if row.get("l2") is not None:
            out[f"physics.check.{row['name']}.l2"] = row["l2"]
        if row.get("linf") is not None:
            out[f"physics.check.{row['name']}.linf"] = row["linf"]
    return out


def metrics_from_uq(report: dict) -> dict:
    out: dict = {}
    for row in report["fields"]:
        for key in ("coverage", "coverage_error", "mean_width", "crps"):
            out[f"physics.{row['field']}.{key}"] = row[key]
    return out
