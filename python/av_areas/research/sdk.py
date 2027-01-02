"""What the research area adds to `av_sdk.Repo`."""
from __future__ import annotations

from pathlib import Path

from . import area, contracts


class Methods:
    def quant_metrics(self, path: str | Path, *, returns_col: str, freq: str = "daily", rf: float = 0.0,
                      record: bool = False, report: str = "quant/metrics-report.json") -> dict:
        """Performance metrics of a returns file; `record=True` commits them as quant.* metrics."""
        return self._operate(area.METRICS, contracts.PerformanceMetrics(
            str(path), returns_col, freq=freq, rf=rf, record=record, report_path=report))

    def quant_backtest(self, directory: str | Path, *, equity: str | None = None, trades: str | None = None,
                       config: str | None = None, data_ref: str | None = None, name: str | None = None,
                       freq: str = "daily", rf: float = 0.0, equity_col: str = "equity") -> dict:
        """Record a finished backtest as a run + commit (see `av quant backtest`)."""
        return self._operate(area.BACKTEST, contracts.RecordBacktest(
            str(directory), equity, equity_col, trades, config, data_ref, name, freq, rf))

    # -- causal lineage + search ------------------------------------------------

    def lineage_link(self, cause_type: str, cause_ref: str, effect_metric: str, *,
                     effect_delta: float | None = None, verified: bool = False) -> dict:
        return self._operate(area.LINK, contracts.LinkCause(cause_type, cause_ref, effect_metric, effect_delta, verified))

    def search_runs(self, metric: str, *, direction: str = "up", min_delta: float = 0.0,
                    project_id: str | None = None) -> list[dict]:
        request = contracts.SearchRuns(metric, direction, min_delta, project_id)
        return self._operate(area.SEARCH_RUNS, request)["matches"]
