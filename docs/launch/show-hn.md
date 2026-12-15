# Show HN draft

**Title:** Show HN: Aether-Vault, version control for model checkpoints that dedups per layer

**Body:**

I got tired of Git LFS storing a full copy of a 7B checkpoint every time I changed one layer, so I built a
content-addressed store that splits safetensors files per tensor and chunks other checkpoints with content-defined
chunking. A second fine-tune stores only what changed.

What it does:

- Hashing is 6-33x faster than Git LFS in my benchmarks and a repo of six fine-tunes is 63% smaller.
- Every command speaks JSON with stable exit codes, so an agent can drive it: commit, diff (semantic, per tensor),
  promote past a policy gate, hand off to the next run.
- Works offline. A push that cannot reach the registry queues locally.
- Registry is one Docker image (FastAPI, Postgres, Redis) with tenants, SSO and an audit log.

Honest limits: it is PolyForm Noncommercial (free for personal, research and evaluation use, commercial use needs a
license), the warm-daemon speed-up is a near-tie with Git LFS on no-op `status`, and fetching a whole checkpoint through
the Python API is about 1.2x slower than MLflow's local file copy. Methodology and raw numbers are in
`development/BENCHMARKS.md`; please try to break them.

Repo: https://github.com/leon1706-lol/Aether-Vault · 15-minute path in the docs.

**Reply notes:** answer licensing questions plainly; do not argue about "open source", the license text is linked;
offer to rerun any benchmark someone disputes.
