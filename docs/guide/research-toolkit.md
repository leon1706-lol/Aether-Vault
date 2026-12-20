# Research toolkit (v1.8.0)

!!! info "AV Main"
    This guide needs AV Main (`pip install aether-vault` or `av edition --set main`).

Numeric checks and records for ML research on models and datasets. General tools are top-level
commands; anything specific to one domain lives under its head command (`av aero`, `av physics`,
`av math`, `av quant`) with `--flags` for the extras. Every command supports `--output json`, and
every `--record`/`--commit` goes through the normal single commit path, so results show up in
`av log`, `av compare`, `av policy` and `av promote` like any other metric.

Install what you need: `pip install aether-vault[sci]` (shared readers, units), then `[aero]`,
`[physics]`, `[math]`, `[quant]`. A command whose extra is missing fails with exit 15 and the
`pip install` hint; nothing else in `av` needs them.

## General tools

### Look inside files: `av inspect`, `av diff --content`

```bash
av inspect weights.safetensors            # tensors: shape, dtype, min/max/mean/std, nan/inf counts
av inspect HEAD~1:data/run.h5 --stats     # a committed version, read without touching the working tree
av inspect sim.nc --units --max-arrays 20
av diff v2 --from v1 --content --rtol 1e-6 --atol 1e-9
av diff v2 --from v1 --content --device auto
```

Formats: safetensors (pure Python), npy/npz, HDF5/NetCDF4/CGNS (h5py), NetCDF3 (scipy), FITS
(astropy), VTK (meshio), Parquet/Arrow/CSV, and `.pt` (torch, weights only). `diff --content` adds,
per changed array, `max_abs`, `max_rel`, `rel_l2`, `frac_changed` and `allclose`. Changed `.ipynb`
files always get a cell-level summary (outputs ignored). `--device` is opt-in: default `cpu`, the
workstation profile sets `auto`.

### Units: `av units`

```bash
av units convert 36 km/h m/s
av units check metrics.json --expect loss=dimensionless --expect latency=ms
av units check --commit HEAD --expect drag=N
```

A commit's metrics may carry a `<key>__unit` sibling; `check` fails (exit 15) on a missing or
dimensionally incompatible unit.

### Sweeps, comparison, cards, reproducibility

```bash
av sweep create --name lr-scan --spec sweep.json --random 20 --seed 7
av sweep run SWEEP_ID --parallel 4
av sweep best SWEEP_ID --metric val_loss --direction min
av compare runs RUN_A RUN_B --metrics val_loss,sharpe --format md
av compare commits v1 v2 --format csv
av card model HEAD --out MODEL_CARD.md --commit
av card data HEAD --inspect
av repro capture --run RUN_ID
av repro check RUN_ID --rtol 1e-6 --metrics val_loss
```

A sweep spec is `{"params": {"lr": [1e-4, 3e-4]}, "command": "python train.py --lr {lr}", "metric":
"val_loss", "direction": "min"}` (JSON, or YAML when PyYAML is installed). Every trial is a child
run: `AV_RUN_ID` is set in its environment and its metrics come from `metrics.json` in its working
directory. State lives in `.av/sweeps/<id>.json`, so a sweep survives a network outage.

`av_sdk.repro.capture()` records RNG states (Python, NumPy, torch CPU/CUDA) and precision settings
(cuDNN determinism, TF32, matmul precision, default dtype, `PYTHONHASHSEED`) from inside a training
process; `restore()` reverses it. `av repro check` re-runs the recorded command and compares
metrics and output arrays within the tolerance.

## `av physics`: surrogate and simulation checks

```bash
av physics validate --pred surrogate.npz --ref cfd.npz --fields p,u --norm all --record
av physics check fields.npz --spec checks.json --record
av physics uq --samples ensemble.npz --truth truth.npz --level 0.9 --record
```

`validate` compares per field (`rel_l2`, `l2`, `linf`, `max_abs`, `max_rel`) and records them as
`physics.<field>.<norm>` metrics. `check` evaluates declarative invariants (`sum` conservation,
`bounds`, `positive`, `monotone`, `finite`, and `residual: module:function` for a PDE residual).
`uq` reports interval coverage, mean width, CRPS and calibration points.

Recorded metrics are gateable with the policy engine, no extra code:

```bash
av policy set main physics.p.rel_l2 "<" --threshold 0.05
av promote candidate --into main      # exit 16 when the surrogate drifted past 5% on p
```

## `av aero`: aerospace utilities and simulation indexing

```bash
av aero isa 11000
av aero isa 36000 --unit ft --delta-t 15
av aero nondim --velocity 250 --length 4.5 --altitude 10000
av aero sim cases/wing --solver auto --commit --tag wing-v3
```

`isa` is the 1976 standard atmosphere up to 86 km (T, p, density, speed of sound, viscosities).
`nondim` gives Reynolds, Mach and dynamic pressure (and Knudsen with `--mean-free-path`). `sim`
indexes an OpenFOAM, SU2, CGNS or FMU case into `<case>/.av-sim.json` (solver, mesh size,
boundaries/variables, final residuals) and, with `--commit`, records the final residuals,
iteration count and `converged` as metrics. The residual history stays in the summary file.

## `av math`: Lean and SymPy

```bash
av math lean proofs/ --diff HEAD~1
av math lean proofs/ --build --timeout 900
av math sympy "(x+1)**2" "x**2+2*x+1" --symbols x
av math sympy --file pairs.jsonl
```

`lean` builds with `lake`/`lean` when installed and inventories declarations, counting `sorry`,
`admit` and extra `axiom`s; `--diff REF` shows added, removed and changed statements and newly
`sorry`'d proofs against a committed version. `sympy` returns `equivalent: true|false|unknown` with
the method used (symbolic simplification, then seeded numeric sampling).

Both turn into scorers for the evaluation harness (plain JSON on stdin, JSON on stdout):

```bash
av eval adapter add lean --command "av math lean --adapter"
av eval adapter add equiv --command "av math sympy --adapter"
```

## `av quant`: generic quantitative-research checks

```bash
av quant metrics returns.csv --returns-col ret --freq daily --ic fwd_ret --signal-col alpha --record
av quant leakage --features X.parquet --labels y.parquet --time-col t --feature-time-col observed_at
av quant cv --times X.parquet --time-col t --n-splits 5 --purge 5 --embargo 0.01 --out folds.json
av quant cv --times X.parquet --time-col t --walk-forward --train 750 --test 60 --commit
av quant dsr --sweep SWEEP_ID --record
av quant dsr --sharpes sharpes.json --obs 750 --trials 200 --pbo --returns-matrix trials.parquet
av quant backtest runs/bt-42 --data-ref HEAD --run momentum-v3
```

* `metrics`: Sharpe, Sortino, drawdown and its duration, Calmar, hit rate, turnover, information
  ratio and IC/rank-IC. Recorded as `quant.<name>`.
* `leakage`: exits 15 when a feature was observed after its decision time or looks too
  correlated with the label; reports overlapping label windows (the case for purged CV).
* `cv`: purged/embargoed k-fold or walk-forward manifests of index ranges with a SHA-256, so a
  split can be cited and reproduced.
* `dsr`: deflated Sharpe ratio of the best of N trials (Bailey and López de Prado), reading the
  trials straight from a sweep (`--sharpe-key`, default `sharpe_period`), plus the probability of
  backtest overfitting (CSCV). Recorded as `quant.dsr` and `quant.pbo`, so a policy can require
  `quant.dsr > 0.95` before promotion.
* `backtest`: registers a run, commits the backtest directory (equity, trades, config) with the
  computed metrics and a `backtest` tag, and notes the data snapshot in `backtest.json` and a
  `data:<hash>` tag. Compare backtests with `av compare runs`.

The SDK mirrors the write paths: `Repo.sweep_create/sweep_run/card/repro_check`,
`Repo.quant_metrics(..., record=True)` and `Repo.quant_backtest(...)`.
