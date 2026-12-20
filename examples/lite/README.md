# AV Lite examples

Each script works in a new temporary folder, or in the folder you pass as the first argument. Install first with
`pip install aether-vault-lite`, then run for example `python 01-version-a-model.py`.

| Script | Shows | Expected end of the output |
|---|---|---|
| `01-version-a-model.py` | Two versions of a model and its log | Two commits, newest first, with `val_loss` |
| `02-safetensors-checkpoint.py` | Only changed layers are stored | `av diff --staged` names one changed layer |
| `03-track-a-dataset.py` | Versions of a dataset folder | `data/test.csv` and `data/train.csv` listed |
| `04-compare-checkpoints.py` | What changed between checkpoints | `changed tensors: ['layers.0.weight', 'layers.1.weight']` |
| `05-restore-previous-model.py` | Tag, train on, go back | `model.bin now holds: good weights` |
| `06-python-sdk.py` | The same from Python | `sound: True` |
| `07-sync-with-remote.py FOLDER URL` | Add a remote, push, clone | `the clone holds: weights to share` |
| `08-upgrade-to-main.py` | The upgrade check | `No repository conversion needed.` |

`07` needs a registry (AV Main or a hosted one). Everything else works offline.
