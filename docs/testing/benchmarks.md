# Benchmarks

`av benchmark` runs nine reproducible benchmarks against Git LFS, DVC and MLflow; every number is measured from a real subprocess or HTTP
call, and a tool that cannot run a benchmark is shown as `not installed`, never guessed.

<!-- AV:BENCH_TABLE_START -->
| # | Benchmark | vs. best competitor | Notes |
|---|---|---|---|
| 1 | Hashing Throughput at Scale | ~6.3–33x faster than Git LFS | 4 GOOD; measured against DVC, Git LFS |
| 2 | Safetensors Layer-Dedup Storage Savings | **63% smaller** than Git LFS | 1 GOOD; measured against DVC, Git LFS, MLflow |
| 3 | Commit + Push Latency, End-to-End | ~1.8–6.6x faster than the best competitor | 4 GOOD; measured against DVC, Git LFS, MLflow |
| 4 | No-Op status/add Speed at Scale | ~1–1.2x faster than Git LFS | 2 OK; measured against DVC, Git LFS |
| 5 | Cold Clone / First Pull Time | ~2.4x faster than DVC | 1 GOOD; measured against DVC, Git LFS |
| 6 | Partial-Checkpoint Fetch (Layer-Level Pull) | faster on 1 of 2 operations; slowest: fetch whole checkpoint (Python API) ~1.2x slower than MLflow; fetch single layer: unique capability (31 ms) | 1 GOOD · 1 OK; measured against DVC, Git LFS, MLflow |
| 7 | Storage Footprint Over N Versions | **63% smaller** than Git LFS | 5 GOOD · 1 OK; measured against DVC, Git LFS, MLflow |
| 8 | Concurrent Multi-User Push Throughput | Aether-only (35 ms / 8 concurrent pushes) | no competitor primitive |
| 9 | Garbage Collection Throughput | Aether-only (308 ms / gc after 20 objects) | no competitor primitive |
<!-- AV:BENCH_TABLE_END -->

| Benchmark | Measures |
|---|---|
| hashing throughput | SHA-256 over large files, native vs Python |
| noop status speed | `status` on an unchanged tree |
| commit/push latency | a small change end to end |
| safetensors dedup | storage after changing one layer |
| partial checkpoint fetch | downloading one layer |
| cold clone | clone time and bytes |
| concurrent push | many writers at once |
| gc throughput | mark and sweep |
| storage footprint curve | growth across a history |

`.github/workflows/benchmarks.yml` captures the published numbers weekly rather than from a maintainer's machine. Methodology and every
raw number: `development/BENCHMARKS.md`; the runner: `benchmarks/README.md`. On a small machine use `av benchmark --lowmem`.

## Notes on method

Captures use the median of five independent runs and a regression gate that needs two slow captures in a row
(`scripts/bench_gate.py`, see `benchmarks/README.md`). A native batch-hash call was measured and rejected: the per-call
overhead it would remove is 0.4% of hashing time on 6000 small files.

**Daemon soak (2026-12-15, one hour, Windows).** `scripts/daemon_soak.py --hours 1` kept a daemon serving commands and sampled its memory every 30 s: it stayed between 50.6 and 51.6 MB (peak +1 MB, budget 40 MB) and the run passed. The raw series is `development/daemon-soak.json`.

## AV Driver

Driver measurements are recorded separately; no speed is claimed without one. See [performance](../driver/io/performance.md).

## AV Driver

`av driver benchmark` reads the same data five ways: plain local files, the SDK, a full download first, and a mount with an
empty and with a warm cache. It works in a scratch repository with a Driver folder of its own. `--quick` is a check;
without it the data set is large and each value is the median of 10 runs. `--budgets benchmarks/driver_budgets.json` fails
when a limit of this computer is missed. Recorded results: `development/BENCHMARKS-driver.md`.
