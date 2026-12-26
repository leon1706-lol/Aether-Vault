# examples/driver/

Runnable recipes for AV Driver. Each takes `av://` addresses (or repository paths) as arguments, so it works on your own
project; `tests/driver/core/test_examples.py` runs every one against a scratch repository. Run `av driver enable` once first.

| File | Shows | Needs |
|---|---|---|
| `training_loop.py` | A plain training loop over a folder of samples, shared among ranks, with prefetch of the next batch | nothing more |
| `inference_server.py` | A small HTTP server whose weights come from one pinned version, tensor by tensor | nothing more |
| `process_data.py` | A pandas job that reads and aggregates CSV files straight from a version | `pandas`, `fsspec` |
| `ci_job.py` | A CI step that mounts exactly one commit, runs a command in it and keeps the receipt | a filesystem driver |
| `ci/` | The same with sealed inputs (`av driver job`): pinned, verified, receipted | a filesystem driver |
