"""av quant (V1.8.0): strategy-agnostic quantitative research checks. Performance metrics, look-ahead
audits, purged/walk-forward split manifests, deflated Sharpe / backtest overfitting, and backtest
records that join the normal run/commit history (so `av compare runs` and policies apply)."""
from pathlib import Path

import click

from av_cli import frame, output
from av_cli.core import ensure_repo

from .. import area, contracts


def _fmt(value) -> str:
    return "-" if value is None else f"{value:.6g}" if isinstance(value, float) else str(value)


_REPORT = click.option("--report", "report_path", default=None, help="With --record: where the report is written.")


@click.group()
def quant() -> None:
    """Quantitative research: metrics, look-ahead audits, CV splits, overfitting control, backtests."""


@quant.command("metrics")
@click.argument("file", type=click.Path(exists=True, dir_okay=False))
@click.option("--returns-col", default=None, help="Column of simple per-period returns.")
@click.option("--date-col", default=None, help="Column of timestamps (groups rows for the IC).")
@click.option("--freq", default="daily", show_default=True, help="daily, weekly, monthly, hourly, minute, or periods per year.")
@click.option("--rf", type=float, default=0.0, show_default=True, help="Annual risk-free rate.")
@click.option("--benchmark-col", default=None, help="Benchmark returns column (adds information ratio, tracking error).")
@click.option("--positions-col", default=None, help="Position/weight column (adds turnover).")
@click.option("--ic", "label_col", default=None, metavar="LABEL_COL", help="Label column; with --signal-col reports IC and rank IC.")
@click.option("--signal-col", default=None, help="Signal column for the IC.")
@click.option("--record", is_flag=True, help="Commit the numbers as quant.* metrics (policy-gateable).")
@_REPORT
def quant_metrics(file: str, returns_col: str | None, date_col: str | None, freq: str, rf: float, benchmark_col: str | None,
                  positions_col: str | None, label_col: str | None, signal_col: str | None, record: bool,
                  report_path: str | None) -> None:
    """Sharpe, Sortino, drawdown, Calmar, hit rate, turnover, information ratio and IC from a returns file."""
    request = contracts.PerformanceMetrics(file, returns_col, date_col, freq, rf, benchmark_col, positions_col,
                                           label_col, signal_col, record, report_path)
    report = frame.run(area.METRICS, request, repo=ensure_repo)
    if output.finish("quant metrics", report):
        return
    for key, value in report["metrics"].items():
        click.echo(f"  {key:<24} {_fmt(value)}")
    if record:
        click.secho("Recorded " + (f"as commit {report['committed'][:7]}" if report["committed"] else "(nothing changed)"), fg="green")


@quant.command("leakage")
@click.option("--features", required=True, type=click.Path(exists=True, dir_okay=False))
@click.option("--labels", required=True, type=click.Path(exists=True, dir_okay=False))
@click.option("--time-col", required=True, help="Decision time of each sample (in both files; matched on it plus --key-col).")
@click.option("--feature-time-col", default=None, help="When each feature value was observed; must not be after the decision time.")
@click.option("--label-time-col", default=None, help="When each label's window ends; reports windows that reach into later samples.")
@click.option("--label-col", default="label", show_default=True)
@click.option("--key-col", default=None, help="Asset/entity id to match rows on.")
@click.option("--max-corr", type=float, default=0.9, show_default=True, help="Features correlated with the label at least this much are flagged.")
def quant_leakage(features: str, labels: str, time_col: str, feature_time_col: str | None, label_time_col: str | None,
                  label_col: str, key_col: str | None, max_corr: float) -> None:
    """Audit features against labels for look-ahead; exit 15 if a feature was observed after its decision time."""
    request = contracts.LookAheadAudit(features, labels, time_col, feature_time_col, label_time_col, label_col,
                                       key_col, max_corr)
    report = frame.run(area.LEAKAGE, request)
    if output.finish("quant leakage", report):
        return
    click.secho(f"No look-ahead found in {report['rows_matched']} matched row(s).", fg="green")
    if report["overlapping_label_windows"]:
        click.secho(f"  {report['overlapping_label_windows']} label window(s) reach into later samples: use purged CV (`av quant cv`).", fg="yellow")


@quant.command("cv")
@click.option("--times", required=True, type=click.Path(exists=True, dir_okay=False), help="File with one row per sample.")
@click.option("--time-col", required=True, help="Sample (decision) time column.")
@click.option("--label-time-col", default=None, help="Label end time: purge exactly the training rows whose labels reach into a test block.")
@click.option("--n-splits", type=int, default=5, show_default=True)
@click.option("--purge", type=int, default=0, show_default=True, help="Samples dropped from training just before each test block.")
@click.option("--embargo", type=float, default=0.0, show_default=True, help="Fraction of the samples dropped from training after each test block.")
@click.option("--walk-forward", is_flag=True, help="Rolling windows instead of k-fold: needs --train and --test.")
@click.option("--train", type=int, default=None, help="Walk-forward training window (samples).")
@click.option("--test", type=int, default=None, help="Walk-forward test window (samples).")
@click.option("--expanding", is_flag=True, help="Walk-forward: train from the first sample instead of a rolling window.")
@click.option("--out", "out_path", type=click.Path(dir_okay=False), default=None, help="Write the manifest here.")
@click.option("--commit", "commit_it", is_flag=True, help="Commit the manifest (defaults --out to quant/cv-manifest.json).")
def quant_cv(times: str, time_col: str, label_time_col: str | None, n_splits: int, purge: int, embargo: float,
             walk_forward: bool, train: int | None, test: int | None, expanding: bool, out_path: str | None,
             commit_it: bool) -> None:
    """Purged/embargoed k-fold or walk-forward split manifest: index ranges, time bounds and a hash."""
    request = contracts.CvSplit(times, time_col, label_time_col, n_splits, purge, embargo, walk_forward, train, test,
                                expanding, out_path, commit_it)
    manifest = frame.run(area.CV_SPLIT, request, repo=ensure_repo)
    if commit_it:
        out_path = out_path or "quant/cv-manifest.json"
    if output.finish("quant cv", manifest):
        return
    click.secho(f"{manifest['method']}: {len(manifest['folds'])} fold(s) over {manifest['n_samples']} samples  "
                f"sha256 {manifest['sha256'][:16]}", bold=True)
    for fold in manifest["folds"]:
        click.echo(f"  fold {fold['fold']}: train {fold['train_size']} (removed {fold['removed']}), test {fold['test_range']}")
    if out_path:
        click.secho(f"Wrote {out_path}" + (f" and committed it as {manifest['committed'][:7]}" if manifest.get("committed") else ""), fg="green")


@quant.command("dsr")
@click.option("--sweep", "sweep_id", default=None, help="Take every completed trial's Sharpe from this sweep.")
@click.option("--sharpe-key", default="sharpe_period", show_default=True, help="Trial metric holding the per-period Sharpe (from `av quant metrics`).")
@click.option("--sharpes", "sharpes_file", type=click.Path(exists=True, dir_okay=False), default=None, help="JSON list, or a csv/parquet column, of per-period Sharpes.")
@click.option("--sharpes-col", default="sharpe", show_default=True)
@click.option("--obs", "observations", type=int, default=None, help="Return observations behind each Sharpe (default: the best trial's `n` metric).")
@click.option("--skew", type=float, default=None, help="Skew of the best strategy's returns (default: its `skew` metric, else 0).")
@click.option("--kurtosis", type=float, default=None, help="Kurtosis (not excess) of the best strategy's returns (default: its `kurtosis` metric, else 3).")
@click.option("--trials", type=int, default=None, help="Trials actually tried, if more than the Sharpes given.")
@click.option("--var-sharpe", type=float, default=None, help="Variance of the trial Sharpes, if you know it.")
@click.option("--pbo", "do_pbo", is_flag=True, help="Also compute the probability of backtest overfitting (needs --returns-matrix).")
@click.option("--returns-matrix", type=click.Path(exists=True, dir_okay=False), default=None, help="Table of per-period returns, one column per trial.")
@click.option("--pbo-splits", type=int, default=16, show_default=True)
@click.option("--record", is_flag=True, help="Commit quant.dsr / quant.pbo as metrics.")
@_REPORT
def quant_dsr(sweep_id: str | None, sharpe_key: str, sharpes_file: str | None, sharpes_col: str, observations: int | None,
              skew: float | None, kurtosis: float | None, trials: int | None, var_sharpe: float | None, do_pbo: bool,
              returns_matrix: str | None, pbo_splits: int, record: bool, report_path: str | None) -> None:
    """Deflated Sharpe ratio of the best of N trials, and optionally the probability of backtest overfitting."""
    request = contracts.DeflatedSharpe(sweep_id, sharpe_key, sharpes_file, sharpes_col, observations, skew, kurtosis,
                                       trials, var_sharpe, do_pbo, returns_matrix, pbo_splits, record, report_path)
    result = frame.run(area.DEFLATED_SHARPE, request, repo=ensure_repo)
    if output.finish("quant dsr", result):
        return
    if "dsr" in result:
        d = result["dsr"]
        click.echo(f"  best Sharpe {d['sharpe_best']:.4g} vs expected max of {d['trials']} trials {d['sharpe_expected_max']:.4g}"
                   f"  ->  DSR {d['dsr']:.4f} (p {d['p_value']:.4f})")
    if "pbo" in result:
        click.echo(f"  PBO {result['pbo']['pbo']:.3f} over {result['pbo']['combinations']} combinations of {result['pbo']['strategies']} strategies")


@quant.command("backtest")
@click.argument("directory", type=click.Path(exists=True, file_okay=False))
@click.option("--equity", "equity_file", default=None, help="Equity (or returns) table; default equity.csv/.parquet in DIRECTORY.")
@click.option("--equity-col", default="equity", show_default=True)
@click.option("--trades", "trades_file", default=None, help="Trades table (a pnl column adds win rate); default trades.csv/.parquet.")
@click.option("--config", "config_file", default=None, help="Strategy config file; default config.json/.yaml in DIRECTORY.")
@click.option("--data-ref", default=None, metavar="REF", help="Commit holding the data this backtest used; noted in backtest.json and as a data:<hash> tag.")
@click.option("--run", "name", default=None, help="Run name (default: the directory name).")
@click.option("--freq", default="daily", show_default=True)
@click.option("--rf", type=float, default=0.0, show_default=True)
def quant_backtest(directory: str, equity_file: str | None, equity_col: str, trades_file: str | None, config_file: str | None,
                   data_ref: str | None, name: str | None, freq: str, rf: float) -> None:
    """Record a finished backtest as a run: metrics from its equity curve, files committed, data snapshot noted."""
    request = contracts.RecordBacktest(str(Path(directory).resolve()), equity_file, equity_col, trades_file,
                                       config_file, data_ref, name, freq, rf)
    result = frame.run(area.BACKTEST, request, repo=ensure_repo)
    if output.finish("quant backtest", result):
        return
    click.secho(f"Backtest {result['name']} recorded as run {result['run_id'][:8]}"
                + (f", commit {result['committed'][:7]}" if result["committed"] else " (nothing changed)"), fg="green")
    for key in ("sharpe", "ann_return", "max_drawdown", "calmar"):
        click.echo(f"  {key:<14} {_fmt(result['metrics'].get(key))}")
