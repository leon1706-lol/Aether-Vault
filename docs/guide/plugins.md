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

trainer = Trainer(callbacks=[AetherVaultCallback(repo=".", metrics=["val_loss"])])
```

The API of each plugin is in the [plugin reference](../reference/plugins.md). A new plugin follows the recipe in
`python/av_plugins/README.md`.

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
