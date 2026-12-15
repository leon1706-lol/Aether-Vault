# Recorded metrics

Every research verb that takes `--record` commits its numbers as flat metrics on the normal commit path, so they show
up in `av diff`, on the run page, in `av compare` and in policy gates. The names are stable; new ones are added, never renamed.

| Verb | Metric names | Direction that is better |
|---|---|---|
| `av physics validate` | `physics.<field>.l2`, `.linf`, `.rel_l2`, `.rmse`, `.allclose` | lower (`allclose`: 1) |
| `av physics check` | `physics.checks.passed`, `physics.checks.failed`, `physics.check.<rule>` | `failed` lower |
| `av physics uq` | `physics.<field>.<key>` for coverage, mean width and CRPS | CRPS lower, coverage near the level |
| `av quant metrics` | `quant.sharpe`, `.sortino`, `.max_drawdown`, `.calmar`, `.hit_rate`, `.n`, ... (every metric except `periods_per_year`) | sharpe higher, drawdown lower |
| `av quant cv` | `quant.cv.folds`, `quant.cv.min_train`, `quant.cv.removed_total` | none (descriptive) |
| `av quant dsr` | `quant.dsr`, `quant.dsr_p_value`, `quant.sharpe_expected_max`, `quant.trials`, `quant.pbo` | `dsr` higher, `pbo` lower |
| `av quant backtest` | the `quant.metrics` names plus `quant.trades`, `quant.win_rate`, `quant.avg_trade_pnl` | as above |
| `av aero sim --commit` | `sim.converged`, `sim.iterations`, `sim.max_residual`, `sim.residual.<field>`, `sim.variables`, mesh sizes | `converged` 1 |

The full report is also written under `physics/` or `quant/` (path set with `--report`) and committed with the metrics.

## Gating on a metric

```bash
av policy set main physics.u.rel_l2 "<" --threshold 0.01
av promote candidate --into main      # exit 16 when the recorded value is not below 0.01
```

The policy reads the metric from the candidate's commit, so a result that was never recorded cannot pass a gate that asks for it.
