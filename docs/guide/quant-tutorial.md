# Quant tutorial

!!! info "AV Main"
    This guide needs AV Main (`pip install aether-vault` or `av edition --set main`).

Checks for backtests that guard against the usual ways they lie. The inputs are `examples/quant/*.csv`: 504 days of
seeded **synthetic** returns with a weak signal, not market data.

## Performance metrics

```bash
av quant metrics examples/quant/returns.csv --returns-col ret --freq daily
```

Sharpe (0.44 on the example), Sortino, drawdown and its duration, Calmar, hit rate, skew and kurtosis. Add
`--benchmark-col` for the information ratio, `--positions-col` for turnover, and `--ic LABEL --signal-col S` for the
information coefficient.

## Look-ahead leakage

```bash
av quant leakage --features examples/quant/features.csv --labels examples/quant/labels.csv --time-col t --feature-time-col observed
```

Exits 15 if any feature was observed after the decision time, or if a feature is nearly a copy of the label
(`--max-corr`). The example is clean; shift `observed` forward and it fails with the offending rows.

## Purged cross-validation

```bash
av quant cv --times examples/quant/returns.csv --time-col idx --n-splits 4 --purge 5 --out folds.json
```

Writes a manifest of train and test index ranges with a hash, so every run can prove it used the same folds. `--embargo`
drops a fraction after each test block, and `--walk-forward --train N --test M` gives rolling windows.

## How many trials were tried?

```bash
av quant dsr --sharpes sharpes.json --obs 504 --pbo
```

The deflated Sharpe ratio corrects the best Sharpe for the number of trials behind it; `--sweep ID` reads them from a
sweep. Record it with `--record` and gate promotion on `quant.dsr`.
