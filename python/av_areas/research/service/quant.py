"""Generic quantitative-research helpers (V1.8.0): performance metrics, look-ahead audits,
purged/walk-forward split manifests, deflated Sharpe and backtest overfitting, and backtest
recording. Strategy-agnostic on purpose: callers hand in returns, signals and timestamps."""
from __future__ import annotations

import csv
import hashlib
import itertools
import json
import math
import uuid
from pathlib import Path
from statistics import NormalDist

from av_engine.sci.formats import MissingExtra, SciError

PERIODS_PER_YEAR = {"daily": 252, "weekly": 52, "monthly": 12, "hourly": 8760, "minute": 525600}
EULER_GAMMA = 0.5772156649015329
_NORMAL = NormalDist()


def _np():
    try:
        import numpy as np
    except ImportError:
        raise MissingExtra("numpy", "quant", "quant analysis") from None
    return np


def periods_per_year(freq: str) -> int:
    if freq in PERIODS_PER_YEAR:
        return PERIODS_PER_YEAR[freq]
    try:
        value = int(freq)
    except ValueError:
        raise SciError(f"--freq must be one of {', '.join(PERIODS_PER_YEAR)} or a whole number of periods per year") from None
    if value < 1:
        raise SciError("--freq must be at least 1 period per year")
    return value


def read_columns(path: str) -> dict:
    """Columns of a csv/parquet/feather file as numpy arrays (timestamps as datetime64)."""
    _np()
    suffix = Path(path).suffix.lower()
    if not Path(path).is_file():
        raise SciError(f"{path}: no such file")
    if suffix not in (".parquet", ".pq", ".feather", ".arrow", ".csv"):
        raise SciError(f"{path}: expected a .csv, .parquet or .feather file")
    try:
        import pyarrow as pa
        import pyarrow.csv as pacsv
        import pyarrow.feather as feather
        import pyarrow.parquet as pq
    except ImportError:
        if suffix != ".csv":
            raise MissingExtra("pyarrow", "quant", f"{suffix} files") from None
        return _read_csv_plain(path)
    readers = {".csv": pacsv.read_csv, ".parquet": pq.read_table, ".pq": pq.read_table}
    try:
        table = readers.get(suffix, feather.read_table)(path)
    except (pa.ArrowException, OSError) as error:
        raise SciError(f"{path}: cannot read as a table ({error})") from None
    return {name: table.column(name).to_numpy(zero_copy_only=False) for name in table.column_names}


def _read_csv_plain(path: str) -> dict:
    np = _np()
    with open(path, newline="", encoding="utf-8") as handle:
        rows = list(csv.reader(handle))
    if len(rows) < 2:
        raise SciError(f"{path}: needs a header and at least one row")
    out = {}
    for i, name in enumerate(rows[0]):
        raw = [r[i] for r in rows[1:] if len(r) > i]
        try:
            out[name] = np.array([float(v) for v in raw])
        except ValueError:
            try:
                out[name] = np.array(raw, dtype="datetime64[ns]")
            except ValueError:
                out[name] = np.array(raw, dtype=object)
    return out


def column(cols: dict, name: str, path: str, *, numeric: bool = True):
    np = _np()
    if name not in cols:
        raise SciError(f"{path}: no column '{name}' (has: {', '.join(list(cols)[:12])})")
    values = cols[name]
    return np.asarray(values, dtype="float64") if numeric else values


# --- performance --------------------------------------------------------------------------------

def _rank(x):
    np = _np()
    _, inverse, counts = np.unique(x, return_inverse=True, return_counts=True)
    ends = np.cumsum(counts)
    return (ends - (counts - 1) / 2.0)[inverse]


def _corr(a, b):
    np = _np()
    if len(a) < 3 or np.std(a) == 0 or np.std(b) == 0:
        return None
    return float(np.corrcoef(a, b)[0, 1])


def ic_stats(signal, label, groups=None) -> dict:
    """Information coefficient: Pearson and Spearman of signal vs label, per group (date) then
    averaged, or one overall value when there are no groups."""
    np = _np()
    ok = np.isfinite(signal) & np.isfinite(label)
    signal, label = signal[ok], label[ok]
    if groups is not None:
        groups = groups[ok]
        series, rank_series = [], []
        for key in np.unique(groups):
            mask = groups == key
            pearson, spearman = _corr(signal[mask], label[mask]), _corr(_rank(signal[mask]), _rank(label[mask]))
            if pearson is not None and spearman is not None:
                series.append(pearson)
                rank_series.append(spearman)
        if not series:
            raise SciError("no group has enough varying rows (3+) to compute an IC")
        arr, rarr = np.array(series), np.array(rank_series)
        std = float(arr.std(ddof=1)) if len(arr) > 1 else 0.0
        return {"ic": float(arr.mean()), "rank_ic": float(rarr.mean()), "ic_std": std, "ic_periods": len(arr),
                "ic_t": float(arr.mean() / std * math.sqrt(len(arr))) if std > 1e-12 else None,
                "ic_ir": float(arr.mean() / std) if std > 1e-12 else None}
    pearson, spearman = _corr(signal, label), _corr(_rank(signal), _rank(label))
    if pearson is None:
        raise SciError("signal or label is constant (or fewer than 3 rows): IC is undefined")
    return {"ic": pearson, "rank_ic": spearman, "ic_std": None, "ic_periods": 1, "ic_t": None, "ic_ir": None}


def _longest_below_peak(equity) -> int:
    np = _np()
    under = equity < np.maximum.accumulate(equity) - 1e-15
    longest = run = 0
    for flag in under:
        run = run + 1 if flag else 0
        longest = max(longest, run)
    return longest


def perf_metrics(returns, *, periods: int, rf: float = 0.0, benchmark=None, positions=None) -> dict:
    """Standard performance numbers from simple per-period returns. Drawdown is a positive fraction."""
    np = _np()
    raw = np.asarray(returns, dtype="float64")
    r = raw[np.isfinite(raw)]
    n = len(r)
    if n < 2:
        raise SciError("need at least 2 return observations")
    if (r <= -1).any():
        raise SciError("a return of -100% or worse makes equity non-positive; check that the column holds simple returns")
    excess = r - rf / periods
    std = float(excess.std(ddof=1))
    mean = float(excess.mean())
    equity = np.concatenate([[1.0], np.cumprod(1 + r)])
    drawdown = float((1 - equity / np.maximum.accumulate(equity)).max())
    ann_return = float(equity[-1] ** (periods / n) - 1)
    downside = float(np.sqrt(np.mean(np.minimum(excess, 0.0) ** 2)))
    centred = r - r.mean()
    m2 = float(np.mean(centred ** 2))
    out = {"n": n, "total_return": float(equity[-1] - 1), "mean": float(r.mean()), "std": float(r.std(ddof=1)),
           "ann_return": ann_return, "ann_vol": float(r.std(ddof=1) * math.sqrt(periods)),
           "sharpe_period": mean / std if std > 1e-15 else None,
           "sharpe": mean / std * math.sqrt(periods) if std > 1e-15 else None,
           "sortino": mean / downside * math.sqrt(periods) if downside > 1e-15 else None,
           "max_drawdown": drawdown, "max_drawdown_duration": _longest_below_peak(equity),
           "calmar": ann_return / drawdown if drawdown > 0 else None, "hit_rate": float(np.mean(r > 0)),
           "skew": float(np.mean(centred ** 3) / m2 ** 1.5) if m2 > 1e-30 else None,
           "kurtosis": float(np.mean(centred ** 4) / m2 ** 2) if m2 > 1e-30 else None, "periods_per_year": periods}
    if benchmark is not None:
        b = np.asarray(benchmark, dtype="float64")
        if len(b) != len(raw):
            raise SciError("benchmark and returns must have the same length")
        active = raw - b
        active = active[np.isfinite(active)]
        te = float(active.std(ddof=1))
        out["tracking_error"] = te * math.sqrt(periods)
        out["information_ratio"] = float(active.mean() / te * math.sqrt(periods)) if te > 1e-15 else None
    if positions is not None:
        p = np.asarray(positions, dtype="float64")
        if p.ndim != 1 or len(p) < 2:
            raise SciError("positions must be a single column with at least 2 rows")
        per_period = float(np.mean(np.abs(np.diff(p))))
        out["turnover"], out["turnover_annual"] = per_period, per_period * periods
    return out


# --- look-ahead audit ---------------------------------------------------------------------------

def leakage_audit(features: dict, labels: dict, *, time_col: str, feature_time_col: str | None, label_col: str,
                  label_time_col: str | None, key_col: str | None, max_corr: float, paths: tuple[str, str]) -> dict:
    np = _np()
    fpath, lpath = paths
    if time_col not in features:
        raise SciError(f"{fpath}: no column '{time_col}'")
    rows = len(next(iter(features.values())))
    if time_col in labels:
        key_cols = ([key_col] if key_col else []) + [time_col]
        for name in key_cols:
            if name not in features or name not in labels:
                raise SciError(f"'{name}' must be a column of both {fpath} and {lpath}")
        keys_f = list(zip(*[features[c] for c in key_cols]))
        index = {k: i for i, k in enumerate(zip(*[labels[c] for c in key_cols]))}
        pairs = [(i, index[k]) for i, k in enumerate(keys_f) if k in index]
        if not pairs:
            raise SciError("no feature row matches a label row on (key, time); check --time-col/--key-col")
        fi, li = (np.array(x) for x in zip(*pairs))
    else:
        if rows != len(next(iter(labels.values()))):
            raise SciError(f"{lpath} has no '{time_col}' column, so rows are matched by position, but the files differ in length")
        fi = li = np.arange(rows)
    decision = features[time_col][fi]
    examples: list[dict] = []
    look_ahead = None
    if feature_time_col:
        if feature_time_col not in features:
            raise SciError(f"{fpath}: no column '{feature_time_col}'")
        observed = features[feature_time_col][fi]
        late = np.nonzero(observed > decision)[0]
        examples = [{"row": int(fi[k]), "feature_time": str(observed[k]), "decision_time": str(decision[k])} for k in late[:20]]
        look_ahead = int(len(late))
    overlap = None
    if label_time_col:
        if label_time_col not in labels:
            raise SciError(f"{lpath}: no column '{label_time_col}'")
        ends = labels[label_time_col][li]
        if (ends < decision).any():
            raise SciError("a label ends before its own decision time (label-time-col < time-col)")
        order = np.argsort(decision, kind="stable")
        d_sorted, e_sorted = decision[order], ends[order]
        overlap = int((e_sorted[:-1] > d_sorted[1:]).sum())
    if label_col not in labels:
        raise SciError(f"{lpath}: no label column '{label_col}'")
    label_values = np.asarray(labels[label_col], dtype="float64")[li]
    skip = {time_col, key_col, feature_time_col}
    suspicious = []
    for name, values in features.items():
        if name in skip or np.asarray(values).dtype.kind not in "fiu":
            continue
        c = _corr(np.asarray(values, dtype="float64")[fi], label_values)
        if c is not None and abs(c) >= max_corr:
            suspicious.append({"feature": name, "corr": c})
    return {"rows_matched": int(len(fi)), "look_ahead_violations": look_ahead, "examples": examples,
            "overlapping_label_windows": overlap, "suspicious_features": suspicious, "max_corr": max_corr,
            "ok": not look_ahead and not suspicious}


# --- split manifests ------------------------------------------------------------------------------

def _ranges(keep) -> list[list[int]]:
    np = _np()
    idx = np.nonzero(keep)[0]
    if len(idx) == 0:
        return []
    cuts = np.nonzero(np.diff(idx) > 1)[0]
    starts = np.concatenate([[idx[0]], idx[cuts + 1]])
    stops = np.concatenate([idx[cuts] + 1, [idx[-1] + 1]])
    return [[int(a), int(b)] for a, b in zip(starts, stops)]


def split_manifest(times, *, label_times=None, n_splits: int = 5, purge: int = 0, embargo: float = 0.0,
                   walk_forward: bool = False, train: int | None = None, test: int | None = None,
                   expanding: bool = False) -> dict:
    """Index ranges (half-open, over the time-sorted samples) for purged k-fold or walk-forward CV."""
    np = _np()
    order = np.argsort(times, kind="stable")
    t = np.asarray(times)[order]
    ends = np.asarray(label_times)[order] if label_times is not None else None
    n = len(t)
    if n < 4:
        raise SciError("need at least 4 samples")
    if purge < 0 or not 0 <= embargo < 1:
        raise SciError("--purge must be >= 0 and --embargo a fraction in [0, 1)")
    if walk_forward:
        if not train or not test or train < 1 or test < 1:
            raise SciError("--walk-forward needs --train N and --test M (sample counts, both >= 1)")
        blocks, start = [], 0
        while start + train + purge + test <= n:
            blocks.append((start + train + purge, start + train + purge + test, 0 if expanding else start))
            start += test
        if not blocks:
            raise SciError(f"{n} samples are too few for train {train} + purge {purge} + test {test}")
    else:
        if n_splits < 2 or n_splits > n:
            raise SciError("--n-splits must be between 2 and the number of samples")
        edges = np.linspace(0, n, n_splits + 1).astype(int)
        blocks = [(int(edges[i]), int(edges[i + 1]), 0) for i in range(n_splits)]
    embargo_n = int(math.ceil(embargo * n))
    position = np.arange(n)
    folds = []
    for i, (a, b, train_from) in enumerate(blocks):
        keep = np.zeros(n, dtype=bool)
        if walk_forward:
            keep[train_from:a - purge] = True
        else:
            keep[:] = True
            keep[a:b] = False
        before = int(keep.sum())
        keep[max(a - purge, 0):a] = False
        if ends is not None:
            keep &= ~((ends >= t[a]) & (t <= t[b - 1]) & (position < a))
        if not walk_forward:
            keep[b:min(b + embargo_n, n)] = False
        folds.append({"fold": i, "train_ranges": _ranges(keep), "test_range": [int(a), int(b)],
                      "train_size": int(keep.sum()), "test_size": int(b - a), "removed": before - int(keep.sum()),
                      "train_time": [str(t[keep][0]), str(t[keep][-1])] if keep.any() else None,
                      "test_time": [str(t[a]), str(t[b - 1])]})
    params = {"n_splits": len(folds), "purge": purge, "embargo": embargo, "walk_forward": walk_forward, "train": train,
              "test": test, "expanding": expanding, "exact_purge": ends is not None}
    body = {"version": 1, "index_space": "position in the samples sorted by time", "n_samples": n,
            "method": "walk-forward" if walk_forward else "purged-kfold", "params": params, "folds": folds}
    body["sha256"] = hashlib.sha256(json.dumps({"params": params, "folds": folds, "n": n}, sort_keys=True,
                                               separators=(",", ":")).encode()).hexdigest()
    return body


# --- deflated Sharpe, PBO -----------------------------------------------------------------------------

def expected_max_sharpe(variance: float, trials: int) -> float:
    """E[max Sharpe] of `trials` zero-skill strategies whose Sharpes have this variance."""
    if trials < 2:
        return 0.0
    return math.sqrt(variance) * ((1 - EULER_GAMMA) * _NORMAL.inv_cdf(1 - 1 / trials)
                                  + EULER_GAMMA * _NORMAL.inv_cdf(1 - 1 / (trials * math.e)))


def deflated_sharpe(sharpes: list[float], *, observations: int, skew: float = 0.0, kurtosis: float = 3.0,
                    trials: int | None = None, variance: float | None = None) -> dict:
    """Bailey & Lopez de Prado (2014). `sharpes` are per-period Sharpe ratios of every trial tried;
    the best is judged against the Sharpe the best of `trials` zero-skill trials would reach."""
    np = _np()
    s = np.asarray([x for x in sharpes if x is not None and math.isfinite(x)], dtype="float64")
    n_trials = trials or len(s)
    if observations < 3:
        raise SciError("--obs (the number of return observations behind each Sharpe) must be at least 3")
    if len(s) < 1 or (variance is None and len(s) < 2):
        raise SciError("need at least 2 trial Sharpes to estimate their variance (or pass --var-sharpe)")
    if n_trials < len(s):
        raise SciError("--trials cannot be smaller than the number of Sharpes given")
    v = variance if variance is not None else float(s.var(ddof=1))
    best = float(s.max())
    sr0 = expected_max_sharpe(v, n_trials)
    denom = 1 - skew * best + (kurtosis - 1) / 4 * best ** 2
    if denom <= 0:
        raise SciError("the skew/kurtosis make the Sharpe estimator variance non-positive; check --skew/--kurtosis")
    scale = math.sqrt(observations - 1) / math.sqrt(denom)
    return {"sharpe_best": best, "sharpe_expected_max": sr0, "trials": n_trials, "observations": observations,
            "variance_trials": v, "skew": skew, "kurtosis": kurtosis, "dsr": _NORMAL.cdf((best - sr0) * scale),
            "p_value": 1 - _NORMAL.cdf((best - sr0) * scale), "psr_vs_zero": _NORMAL.cdf(best * scale)}


def pbo(matrix, *, splits: int = 16) -> dict:
    """Probability of backtest overfitting by combinatorially symmetric cross-validation: rows are
    periods, columns are strategies/trials."""
    np = _np()
    m = np.asarray(matrix, dtype="float64")
    if m.ndim != 2 or m.shape[1] < 2:
        raise SciError("the returns matrix needs at least 2 strategy columns")
    if splits < 2 or splits % 2 or splits > 20:
        raise SciError("--pbo-splits must be an even number between 2 and 20")
    if m.shape[0] < splits * 2:
        raise SciError(f"{m.shape[0]} rows are too few for {splits} blocks")
    cols = m.shape[1]
    blocks = np.array_split(np.arange(m.shape[0]), splits)
    count = np.array([b.size for b in blocks], dtype="float64")
    total = np.array([m[b].sum(0) for b in blocks])
    squares = np.array([(m[b] ** 2).sum(0) for b in blocks])

    def sharpe(rows):
        n = count[rows].sum()
        mean = total[rows].sum(0) / n
        var = np.maximum(squares[rows].sum(0) / n - mean ** 2, 1e-18)
        return mean / np.sqrt(var)

    logits = []
    for chosen in itertools.combinations(range(splits), splits // 2):
        inside = list(chosen)
        outside = [i for i in range(splits) if i not in chosen]
        best = int(np.argmax(sharpe(inside)))
        oos = sharpe(outside)
        rank = 1 + int((oos < oos[best]).sum()) + 0.5 * int((oos == oos[best]).sum() - 1)
        omega = rank / (cols + 1)
        logits.append(math.log(omega / (1 - omega)))
    arr = np.array(logits)
    return {"pbo": float((arr <= 0).mean()), "combinations": len(arr), "strategies": cols, "splits": splits,
            "mean_logit": float(arr.mean())}


# --- backtest recording ------------------------------------------------------------------------------

def _find(repo_root: Path, directory: Path, explicit: str | None, stems: tuple, exts: tuple) -> Path | None:
    if explicit:
        for base in (Path.cwd(), repo_root, directory):
            path = Path(explicit) if Path(explicit).is_absolute() else base / explicit
            if path.is_file():
                return path
        return None
    return next((directory / f"{s}{e}" for s in stems for e in exts if (directory / f"{s}{e}").is_file()), None)


def run_backtest(repo_root: Path, directory: Path, *, equity_file: str | None, trades_file: str | None,
                 config_file: str | None, data_ref: str | None, name: str | None, freq: str, rf: float,
                 equity_col: str) -> dict:
    """Record a finished backtest as a run: metrics from its equity curve, the directory committed
    (equity, trades, config), the data snapshot noted, the run closed. Local-first."""
    from av_areas.runs.service.runs import register_run
    from av_areas.runs.service.sweeps import _finish_remote
    from av_engine.commitpath import capture_code_pointer
    from av_engine.refs import resolve_commit
    from av_engine.repo import load_config
    from av_engine.treecommit import commit_scoped_paths

    try:
        rel_dir = str(directory.resolve().relative_to(repo_root.resolve())).replace("\\", "/")
    except ValueError:
        raise SciError("the backtest directory must be inside the repository") from None
    tables = (".parquet", ".csv", ".feather")
    equity_path = _find(repo_root, directory, equity_file, ("equity", "returns"), tables)
    if equity_path is None:
        raise SciError(f"no equity file: put equity.csv/.parquet in {directory.name}/ or pass --equity")
    cols = read_columns(str(equity_path))
    if equity_col in cols:
        eq = column(cols, equity_col, str(equity_path))
        if (eq <= 0).any():
            raise SciError(f"{equity_path.name}: '{equity_col}' must hold positive equity levels")
        returns = eq[1:] / eq[:-1] - 1
    else:
        alt = next((c for c in ("returns", "return", "ret") if c in cols), None)
        if alt is None:
            raise SciError(f"{equity_path.name}: no '{equity_col}' column and no returns column (has: {', '.join(cols)})")
        returns = column(cols, alt, str(equity_path))
    metrics = perf_metrics(returns, periods=periods_per_year(freq), rf=rf)
    recorded = {f"quant.{k}": v for k, v in metrics.items() if v is not None and k != "periods_per_year"}

    trades_path = _find(repo_root, directory, trades_file, ("trades",), tables)
    if trades_path is not None:
        trades = read_columns(str(trades_path))
        recorded["quant.trades"] = int(len(next(iter(trades.values()))))
        pnl_name = next((c for c in ("pnl", "profit", "net_pnl") if c in trades), None)
        if pnl_name:
            pnl = column(trades, pnl_name, str(trades_path))
            recorded["quant.win_rate"] = float((pnl > 0).mean())
            recorded["quant.avg_trade_pnl"] = float(pnl.mean())
    config_path = _find(repo_root, directory, config_file, ("config",), (".json", ".yaml", ".yml"))

    data_commit = None
    if data_ref:
        found = resolve_commit(repo_root, data_ref)
        if found is None:
            raise SciError(f"--data-ref: unknown ref or commit: {data_ref}")
        data_commit = found["hash"]

    cfg = load_config(repo_root)
    run_id = str(uuid.uuid4())
    register_run(repo_root, {"id": run_id, "project_id": cfg["project_id"], "name": name or f"backtest:{directory.name}",
                                 "parent_run_id": None, "code_pointer": capture_code_pointer(repo_root),
                                 "kind": "train", "improver_id": None})
    summary = {"run_id": run_id, "name": name or directory.name, "metrics": metrics, "data_commit": data_commit,
               "equity_file": equity_path.name, "trades_file": trades_path.name if trades_path else None,
               "config_file": config_path.name if config_path else None, "freq": freq, "rf": rf}
    (directory / "backtest.json").write_text(json.dumps(summary, indent=2, sort_keys=True, default=str), encoding="utf-8", newline="\n")
    tags = tuple(t for t in ("backtest", f"data:{data_commit[:12]}" if data_commit else None) if t)
    try:
        commit_hash = commit_scoped_paths(repo_root, [rel_dir], f"backtest {summary['name']}", tags=tags, metrics=recorded,
                                          run_id=run_id, result_sink=lambda _result: None)
    except BaseException:
        _finish_remote(repo_root, run_id, False, {})
        raise
    _finish_remote(repo_root, run_id, True, recorded)
    return {**summary, "committed": commit_hash, "recorded_metrics": recorded}
