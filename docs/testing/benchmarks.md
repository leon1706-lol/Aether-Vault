# Benchmarks

`av benchmark` runs nine reproducible benchmarks against Git LFS, DVC and MLflow; every number is measured from a real subprocess or HTTP
call, and a tool that cannot run a benchmark is shown as `not installed`, never guessed.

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
