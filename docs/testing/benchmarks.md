# Benchmarks

`av benchmark` runs nine reproducible benchmarks against Git LFS, DVC and MLflow; every number is measured from a real subprocess or HTTP
call, and a tool that cannot run a benchmark is shown as `not installed`, never guessed.

<!-- AV:BENCH_TABLE_START -->
| # | Benchmark | vs. best competitor | Notes |
|---|---|---|---|
| 1 | Hashing Throughput at Scale | ~6–33x faster than Git LFS | 4 GOOD; measured against DVC, Git LFS |
| 2 | Safetensors Layer-Dedup Storage Savings | **63% smaller** than Git LFS | 1 GOOD; measured against DVC, Git LFS, MLflow |
| 3 | Commit + Push Latency, End-to-End | ~1.7–6.2x faster than the best competitor | 4 GOOD; measured against DVC, Git LFS, MLflow |
| 4 | No-Op status/add Speed at Scale | ~1.1–1.2x faster than Git LFS | 2 OK; measured against DVC, Git LFS |
| 5 | Cold Clone / First Pull Time | ~2.4x faster than DVC | 1 GOOD; measured against DVC, Git LFS |
| 6 | Partial-Checkpoint Fetch (Layer-Level Pull) | faster on 1 of 2 operations; slowest: fetch whole checkpoint (Python API) ~1.3x slower than MLflow; fetch single layer: unique capability (24 ms) | 1 GOOD · 1 OK; measured against DVC, Git LFS, MLflow |
| 7 | Storage Footprint Over N Versions | **63% smaller** than Git LFS | 5 GOOD · 1 OK; measured against DVC, Git LFS, MLflow |
| 8 | Concurrent Multi-User Push Throughput | Aether-only (38 ms / 8 concurrent pushes) | no competitor primitive |
| 9 | Garbage Collection Throughput | Aether-only (223 ms / gc after 20 objects) | no competitor primitive |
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
