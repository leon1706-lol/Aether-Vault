# Framework plugins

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
