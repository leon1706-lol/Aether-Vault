# Whole projects and your whole computer

## One project, several tools

`av migrate ./my-project` reads everything it finds in the folder as one plan:

- the Git history, with DVC data filled in at each commit;
- runs from MLflow, Weights & Biases and TensorBoard, each on its own `imported-...` branch.

A run is linked to a commit only when it names that commit itself (MLflow and Weights & Biases record it). Nothing is
guessed from times. The report lists the links, how many runs have none, and the bytes stored once although several
files held them.

## What is on this computer

```bash
av migrate scan                 # the usual places of the supported tools
av migrate scan ~/work ~/data   # and your own folders, one level deep
```

Each line shows size, tool, whether it is already in AV, and the command that moves it. Only names, sizes and small
description files are read. Nothing is changed.

## Several projects at once

```bash
av migrate ./vision ./language ./tabular
```

One plan per folder, one question for all of them, one after the other. A project that fails does not stop the others,
and the command ends with exit code 30 and names what is left.

## Setup changes as a patch

```bash
av migrate suggest mig_1a2b3c4d           # writes av-setup.patch and prints it; changes nothing
av migrate suggest mig_1a2b3c4d --apply   # asks, then makes one commit that `av revert` undoes
```

| Found | Proposed |
|---|---|
| `mlflow.start_run`, `wandb.init` | `link_run()` after it, so the run names the AV commit (AV Main) |
| A `Trainer(...)` of Transformers or Lightning without callbacks | The Aether-Vault callback (AV Main) |
| `git lfs pull`, `dvc pull` as a CI step | `av pull` |
| LFS patterns in `.gitattributes` | A note in `.avattributes`; AV stores large files by itself |
| `dvc.yaml`, `MLproject` | `av-proposals/repro.sh` with one `av repro capture` per step |
| A W&B sweep file | An `av sweep` spec in `av-proposals/` |

Only these patterns are touched. Everything else that was seen is listed as not changed, and your original files stay.
