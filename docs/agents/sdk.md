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

## Migration from Python

```python
from av_sdk import Migration

migration = Migration.from_path("./my-project")          # or Migration.from_source("huggingface", "hf://owner/model")
print(migration.plan().summary())                        # looks only
migration.run(verify=True, preserve_history=True)
report = migration.report()
certificate = migration.certificate()                    # None when the run did not finish
checked = migration.verify(against_source=True)
migration.rollback()
```

`plan()` writes nothing. `run(on_secret="exclude")` answers the question a found secret would otherwise ask; see
[secrets and personal data](../integrations/privacy.md).

## The storage contract (`av_sdk.storage`)

The one module that system-level readers (AV Driver, other file-system or loader code) may import. It is version `1.0`
(`storage.CONTRACT_VERSION`), works on a Lite-only install and pulls in no server package. Everything is read-only
except `LocalObjects.put`; commits still go through the single commit writer.

```python
from av_sdk import storage

repo = storage.open_repository("path/inside/a/repo")
snap = repo.resolve("main")                      # a commit, read once and pinned: nothing about it changes later
entry = snap.files["model.safetensors"]          # FileEntry: size, hash, kind (whole/layered/chunked), pieces
data = b"".join(repo.objects.read(entry.pieces[1].digest, 0, 4096))   # a byte range of one object, unverified
repo.objects.fetch(entry.pieces[1].digest, dest)                      # the whole object, verified, atomic

with storage.open_remote("https://registry.example", "my-project", storage.credential_for("https://registry.example")) as remote:
    snap = remote.resolve("v1.2.0")              # branch, tag or full hash; refused when it cannot be re-hashed
    remote.capabilities()                        # range_reads, batch_download, resume, ...
```

* **Pieces.** A file is one piece, its layers, or its chunks. Layers carry no offsets (they are the running sum in list
  order, the first being the `__header__`); chunks carry offsets. A gap, an overlap or a total that is not the file size is
  `integrity_failed`. A commit with the old `code`/`artifacts` tree is `format_unsupported`; a path that could escape is
  `integrity_failed`.
* **Trust.** `resolve` re-hashes a commit (`verified=False` when a registry row came without its payload; a remote refuses
  such a row unless `allow_unverified=True`). `read` returns unverified bytes; `fetch` and `verify_file` hash.
* **Compressed objects** (`avz1`) have no random access: `raw_path_or_none` returns `None` for them and `read` decodes.
* **Errors** are `StorageError` (a `SDKError`) with the published `code`, the matching `exit_code` and a stable `reason`
  such as `unknown_revision`, `unavailable_offline`, `hash_mismatch`, `cancelled`.
* **Locks.** The contract never holds the repository lock while data is served. Commits, refs and objects are immutable, and
  `av gc --local` keeps every object a commit still names, so a mounted commit stays readable.
* **A name without reading it.** `repo.commit_of(ref)` gives the commit a branch or tag points to, and
  `repo.has_commit(commit)` whether it is still there (AV Lite 1.16). AV Driver uses them to mount from its index.
* **Stability.** `tests/driver/core/storage_signatures.txt` snapshots the public signatures; a change that is not additive
  needs a new `CONTRACT_VERSION`.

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
