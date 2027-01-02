"""Quantitative operations: metrics, look-ahead audits, splits, overfitting control and recorded backtests."""
from __future__ import annotations

import json
from pathlib import Path

from av_areas.runs.service.sweeps import SweepError, load_sweep
from av_core.errors import AVError
from av_engine.sci.formats import SciError

from .. import contracts
from . import quant
from .inputs import reading, record, repository


def metrics(request: contracts.PerformanceMetrics, context) -> dict:
    if not request.returns_col and not request.label_col:
        raise AVError("validation", "give --returns-col for performance metrics and/or --ic with --signal-col")
    if bool(request.label_col) != bool(request.signal_col):
        raise AVError("validation", "--ic LABEL_COL and --signal-col go together")
    file = request.file
    with reading():
        cols = quant.read_columns(file)
        found: dict = {}
        if request.returns_col:
            found.update(quant.perf_metrics(
                quant.column(cols, request.returns_col, file), periods=quant.periods_per_year(request.freq),
                rf=request.rf,
                benchmark=quant.column(cols, request.benchmark_col, file) if request.benchmark_col else None,
                positions=quant.column(cols, request.positions_col, file) if request.positions_col else None))
        if request.label_col:
            groups = quant.column(cols, request.date_col, file, numeric=False) if request.date_col else None
            found.update(quant.ic_stats(quant.column(cols, request.signal_col, file),
                                        quant.column(cols, request.label_col, file), groups))
    recorded = {f"quant.{k}": v for k, v in found.items() if v is not None and k != "periods_per_year"}
    report = {"file": file, "freq": request.freq, "rf": request.rf, "metrics": found}
    if request.record:
        report["committed"] = record(context, "quant", "metrics", report, recorded,
                                     request.report_path or "quant/metrics-report.json")
    report["recorded_metrics"] = recorded
    return report


def leakage(request: contracts.LookAheadAudit, context) -> dict:
    with reading():
        report = quant.leakage_audit(
            quant.read_columns(request.features), quant.read_columns(request.labels), time_col=request.time_col,
            feature_time_col=request.feature_time_col, label_col=request.label_col,
            label_time_col=request.label_time_col, key_col=request.key_col, max_corr=request.max_corr,
            paths=(request.features, request.labels))
    if not report["ok"]:
        problems = []
        if report["look_ahead_violations"]:
            problems.append(f"{report['look_ahead_violations']} row(s) use a feature observed after the decision time")
        if report["suspicious_features"]:
            problems.append("feature(s) too correlated with the label: "
                            + ", ".join(s["feature"] for s in report["suspicious_features"]))
        raise AVError("validation", "; ".join(problems), report)
    return report


def split(request: contracts.CvSplit, context) -> dict:
    times = request.times
    with reading():
        cols = quant.read_columns(times)
        stamps = quant.column(cols, request.time_col, times, numeric=False)
        ends = quant.column(cols, request.label_time_col, times, numeric=False) if request.label_time_col else None
        manifest = quant.split_manifest(stamps, label_times=ends, n_splits=request.n_splits, purge=request.purge,
                                        embargo=request.embargo, walk_forward=request.walk_forward,
                                        train=request.train, test=request.test, expanding=request.expanding)
    if request.commit:
        folds = manifest["folds"]
        recorded = {"quant.cv.folds": len(folds), "quant.cv.min_train": min(f["train_size"] for f in folds),
                    "quant.cv.removed_total": sum(f["removed"] for f in folds)}
        manifest["committed"] = record(context, "quant", "cv", manifest, recorded,
                                       request.out_path or "quant/cv-manifest.json")
    elif request.out_path:
        target = Path(request.out_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8", newline="\n")
    return manifest


def _sharpes(request: contracts.DeflatedSharpe, context, out: dict) -> tuple[list[float], dict]:
    """The trial Sharpes of the sweep or the file, and the metrics of the best trial when a sweep says them."""
    key = request.sharpe_key
    if request.sweep_id:
        try:
            found = load_sweep(repository(context), request.sweep_id)
        except SweepError as error:
            raise SciError(str(error)) from None
        scored = [t for t in found["trials"]
                  if t["status"] == "completed" and isinstance(t["metrics"].get(key), (int, float))]
        out["sweep"] = found["id"]
        best = max(scored, key=lambda t: t["metrics"][key])["metrics"] if scored else {}
        return [t["metrics"][key] for t in scored], best
    file = request.sharpes_file
    if not file:
        return [], {}
    if file.lower().endswith(".json"):
        raw = json.loads(Path(file).read_text(encoding="utf-8"))
        return [float(x) for x in (raw["sharpes"] if isinstance(raw, dict) else raw)], {}
    return list(quant.column(quant.read_columns(file), request.sharpes_col, file)), {}


def deflated_sharpe(request: contracts.DeflatedSharpe, context) -> dict:
    if not (request.sweep_id or request.sharpes_file or (request.pbo and request.returns_matrix)):
        raise AVError("validation", "give --sweep ID or --sharpes FILE (and/or --pbo --returns-matrix FILE)")
    if request.pbo and not request.returns_matrix:
        raise AVError("validation", "--pbo needs --returns-matrix FILE")
    result: dict = {}
    with reading():
        sharpes, best = _sharpes(request, context, result)
        if sharpes or request.var_sharpe is not None:
            observations = request.observations or best.get("n")
            if not observations:
                raise SciError("--obs is required (the number of return observations behind each Sharpe)")
            result["dsr"] = quant.deflated_sharpe(
                sharpes, observations=int(observations),
                skew=request.skew if request.skew is not None else float(best.get("skew", 0.0)),
                kurtosis=request.kurtosis if request.kurtosis is not None else float(best.get("kurtosis", 3.0)),
                trials=request.trials, variance=request.var_sharpe)
        if request.pbo:
            cols = quant.read_columns(request.returns_matrix)
            names = [c for c, v in cols.items() if getattr(v, "dtype", None) is not None and v.dtype.kind in "fiu"]
            result["pbo"] = quant.pbo(quant._np().column_stack([cols[c] for c in names]), splits=request.pbo_splits)
    recorded: dict = {}
    if "dsr" in result:
        dsr = result["dsr"]
        recorded.update({"quant.dsr": dsr["dsr"], "quant.dsr_p_value": dsr["p_value"],
                         "quant.sharpe_expected_max": dsr["sharpe_expected_max"], "quant.trials": dsr["trials"]})
    if "pbo" in result:
        recorded["quant.pbo"] = result["pbo"]["pbo"]
    if request.record:
        result["committed"] = record(context, "quant", "dsr", result, recorded,
                                     request.report_path or "quant/dsr-report.json")
    result["recorded_metrics"] = recorded
    return result


def backtest(request: contracts.RecordBacktest, context) -> dict:
    root = repository(context)
    with reading():
        return quant.run_backtest(root, (root / request.directory).resolve(), equity_file=request.equity_file,
                                  trades_file=request.trades_file, config_file=request.config_file,
                                  data_ref=request.data_ref, name=request.name, freq=request.freq, rf=request.rf,
                                  equity_col=request.equity_col)
