# Framework plugins

!!! info "AV Main"
    This guide needs AV Main (`pip install aether-vault` or `av edition --set main`).

Plugins commit checkpoints from your training framework through the same single commit path as the CLI. Each one is a thin seam over
`python/av_plugins/_shared.py` (`commit_scoped()` and `push_pending()`); none calls the commit writer directly.

| Framework | Entry point | Importing an existing run |
|---|---|---|
| PyTorch Lightning | `av_plugins.lightning` | `av import-lightning` |
| HuggingFace Transformers | `av_plugins.transformers` | `av import-transformers` |
| MLflow | `av_plugins.mlflow` | `av import-mlflow` |
| Vanilla PyTorch | `av_plugins.pytorch` | `av import-pytorch` |

```python
from av_plugins.lightning import AetherVaultCallback

trainer = Trainer(callbacks=[AetherVaultCallback(tag="experiment-1")])
```

The API of each plugin is in the [plugin reference](../reference/plugins.md). A new plugin follows the recipe in
`python/av_plugins/README.md`.

## More training libraries

Each needs AV Main and its extra, for example `pip install "aether-vault[keras]"`.

| Library | Extra | Use | What is committed |
|---|---|---|---|
| Keras 3, `tf.keras` | `keras` | `callbacks=[AetherVaultCallback("checkpoints/model.keras")]` | The model or weights after each epoch, with its metrics |
| TensorFlow | `keras` | `commit_checkpoint(folder, message)` | A checkpoint or SavedModel folder |
| JAX, Flax | `jax` | `AetherVaultCheckpointer("checkpoints").save(step, state)` | One Orbax folder per step |
| Accelerate | `accelerate` | `save_state(accelerator, "checkpoints/step-100")` | The saved state, once, from the main process |
| PEFT | `peft` | `save_adapter(model, "adapters/lora-1")` | The adapter and a note of its base model |
| TRL | `trl` | `callbacks=[AetherVaultTrlCallback()]` | Checkpoints, with reward and preference numbers |
| scikit-learn | `sklearn` | `save_model(model, "models/forest.skops", scores={...})` | The model, its parameters and scores |
| XGBoost | `xgboost` | `callbacks=[AetherVaultCallback("models/booster.json")]` | The booster every N rounds |
| LightGBM | `lightgbm` | `callbacks=[aether_vault_callback("models/booster.txt")]` | The booster every N rounds |

A `.skops` file can be loaded safely. A `.pkl` is stored as it is; AV never loads it.

Open only LightGBM model files you trust: LightGBM has a known flaw with crafted model files that has no fixed release yet.

## Notebooks and pipelines

| Tool | Extra | Use |
|---|---|---|
| Jupyter | `jupyter` | `%load_ext av_plugins.jupyter`, then `%av status` or `%%av_commit "message" path` |
| Airflow | `airflow` | `AetherVaultCommitOperator(task_id=..., paths=[...], repo=...)` |
| Prefect | `prefect` | `commit_task(paths, message, repo=...)` |
| Dagster | `dagster` | `resources={"io_manager": AetherVaultIOManager(repo=...)}` |
| Ray Train | `ray` | `RunConfig(callbacks=[AetherVaultCallback("checkpoints")])` |

The commits carry the run id of the Airflow, Prefect or Dagster run.

## Beside another experiment tracker

`av_plugins.trackers.link_run()` writes the AV commit into the active MLflow, W&B, Comet or ClearML run and returns a tag
naming that run for your next commit, so both tools can be used side by side.

## Writing a plugin

A plugin is one module plus a call into the seam in `av_plugins._shared`; it never shells out to the CLI, changes the
working directory or calls `av_cli.core` directly, and a test (`tests/test_plugin_seam_guard.py`) enforces that.

1. Import the framework lazily inside functions, and raise an `ImportError` that names the extra to install.
2. Find the repository once with `resolve_repo_root(path)` from whatever output path the framework hands you.
3. On every save event call `commit_scoped(repo_root, paths, message, tags=..., metrics=...)`. It commits only your paths,
   so a person's staged files are untouched, an unchanged re-save is a no-op, and a missing path is skipped.
4. At the end of training call `push_pending(repo_root)` so work queued while the registry was unreachable is sent.
5. Offer an `import_*()` function for artifacts that already exist, register the extra in `pyproject.toml`, and add tests
   next to the others in `tests/test_plugins.py`.

The commit your plugin makes is the same commit the CLI and the SDK make: same payload, run id, environment snapshot id and
queued-when-offline behaviour. That parity is pinned by the "seam" tests in `tests/test_plugins.py`.

## Without the plugins: AV Driver

Frameworks can also read versions directly with the Driver's [PyTorch, TensorFlow and fsspec adapters](../driver/integrations/python.md).
