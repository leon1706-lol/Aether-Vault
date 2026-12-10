# Python SDK

`av_sdk.Repo` drives the same single commit path as the CLI and returns the same dict payloads.

```python
from av_sdk import Repo

with Repo("/path/to/repo") as r:
    r.add("checkpoints/")
    r.run_start("sweep-7")
    c = r.commit("epoch 12", metrics={"val_loss": 0.31}, no_upload=True)
    r.run_finish(metrics={"final_loss": 0.29})
    print(r.diff_semantic()["summary"])
    r.context_note("LR 3e-4 diverged at step 9k, keep 1e-4")
```

Errors raise `SDKError` with `.code`, `.message` and `.exit_code`, mirroring the CLI exit codes (see [exit codes](../reference/exit-codes.md)).
The full API is in the [SDK reference](../reference/sdk.md).

| Task | CLI | SDK |
|---|---|---|
| inspect | `av --output json status` | `r.status()` |
| stage | `av add p/` | `r.add("p/")` |
| persist | `av --output json commit -m m` | `r.commit(...)` |
| drain | `av push` | `r.push()` |
| prefetch | `av fetch p/ --layer L` | `r.fetch(["p/"], layers=["L"])` |
| what moved | `av diff v2` | `r.diff_semantic("v2")` |
