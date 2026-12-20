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

## AV Lite from Python

The SDK is the same in both editions. In AV Lite the methods marked AV Main raise `edition_required`.

```python
from av_sdk import Repo

with Repo.init("my-project") as repo:
    repo.add("model.safetensors")
    repo.commit("epoch 12", metrics={"val_loss": 0.031})
    print(repo.compare()["artifacts"])
    print(repo.verify())
```

## Every method and its edition

<!-- AV:SDK_EDITIONS_START -->
| Method | AV Lite | AV Main |
|---|---|---|
| `add` | yes | yes |
| `blackboard_post` | — | yes |
| `blackboard_resolve` | — | yes |
| `branch` | yes | yes |
| `branches` | yes | yes |
| `budget_consume` | — | yes |
| `budget_set` | — | yes |
| `budget_show` | — | yes |
| `canary_run` | — | yes |
| `capabilities` | yes | yes |
| `card` | — | yes |
| `checkout` | yes | yes |
| `commit` | yes | yes |
| `compare` | yes | yes |
| `context_note` | — | yes |
| `critique_add` | — | yes |
| `critique_finalize` | — | yes |
| `delete_tag` | yes | yes |
| `diff_semantic` | yes | yes |
| `edition` | yes | yes |
| `eval_freeze` | — | yes |
| `eval_reveal` | — | yes |
| `eval_score` | — | yes |
| `eval_show` | — | yes |
| `fetch` | yes | yes |
| `freeze_set` | — | yes |
| `freeze_status` | — | yes |
| `gc_local` | yes | yes |
| `handoff_dict` | — | yes |
| `improver_apply` | — | yes |
| `improver_current` | — | yes |
| `improver_lineage` | — | yes |
| `improver_promote` | — | yes |
| `improver_propose` | — | yes |
| `improver_register` | — | yes |
| `improver_review` | — | yes |
| `improver_rollback` | — | yes |
| `improver_show` | — | yes |
| `improver_use` | — | yes |
| `init` | yes | yes |
| `lessons_show` | — | yes |
| `lessons_update` | — | yes |
| `lineage_link` | — | yes |
| `log` | yes | yes |
| `plan_attach` | — | yes |
| `plan_create` | — | yes |
| `publish_handoff` | — | yes |
| `push` | yes | yes |
| `quant_backtest` | — | yes |
| `quant_metrics` | — | yes |
| `repro_check` | — | yes |
| `restore` | yes | yes |
| `review_submit` | — | yes |
| `rm` | yes | yes |
| `run_finish` | — | yes |
| `run_start` | — | yes |
| `sandbox_run` | — | yes |
| `sandbox_status` | — | yes |
| `search_runs` | — | yes |
| `show` | yes | yes |
| `status` | yes | yes |
| `strategy_add` | — | yes |
| `sweep_create` | — | yes |
| `sweep_run` | — | yes |
| `tag` | yes | yes |
| `tags` | yes | yes |
| `tool_manifest_set` | — | yes |
| `unstage` | yes | yes |
| `verify` | yes | yes |
<!-- AV:SDK_EDITIONS_END -->
