# r/mlops draft

**Title:** Per-layer dedup and a JSON CLI for versioning checkpoints: Aether-Vault (feedback wanted)

I built a version-control tool for model checkpoints and datasets and want it picked apart by people who run
training pipelines.

- **Storage:** safetensors are split per tensor; other checkpoints use content-defined chunking. Six fine-tunes of
  the same base take 63% less space than Git LFS in my fixture.
- **Speed:** hashing 6-33x faster than Git LFS; commit plus push 1.8-6.6x faster than the best competitor in my runs.
- **Provenance:** commits carry metrics, run ids, environment snapshots and optional ed25519 signatures; `av diff`
  shows which tensors changed.
- **Automation:** `--output json` everywhere, stable exit codes, a Python SDK, and plugins for Lightning, Transformers,
  PyTorch and MLflow.

| Benchmark | Result |
|---|---|
| Hashing at scale | 6.3-33x faster than Git LFS |
| Storage over N versions | 63% smaller than Git LFS |
| Commit + push | 1.8-6.6x faster than the best competitor |
| No-op status/add | about 1-1.2x faster than Git LFS (a near-tie) |
| Whole-checkpoint fetch (Python API) | about 1.2x slower than MLflow's local file copy |

Limits: PolyForm Noncommercial license; benchmarks are on one Windows machine and listed with methodology in
`development/BENCHMARKS.md`. What would stop you from trying it?
