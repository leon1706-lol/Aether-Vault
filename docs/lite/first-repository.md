# Your first AV Lite repository

This page takes a few minutes. Every step works offline.

## 1. Install

```bash
pip install aether-vault-lite
```

## 2. Create a repository

Go to a folder with your project, or make a new one.

```bash
mkdir my-project
cd my-project
python -c "open('model.bin','wb').write(bytes(range(256))*4096)"
python -c "open('train.csv','w').write('id,label\n1,cat\n2,dog\n')"
av init
```

`av init` creates a hidden `.av` folder. That is the whole repository.

## 3. Save a version

```bash
av add model.bin train.csv
av status
av commit -m "first model" --metric val_loss=0.031
```

`add` picks the files. `commit` saves a snapshot. A commit is a saved state that you can return to.

```text
[bc84d98] first model
  Metrics: {'val_loss': 0.031}
```

## 4. Name it, then change it

```bash
av tag create best
python -c "open('model.bin','ab').write(b'more training')"
av diff --working
av add model.bin
av diff --staged
av commit -m "second model" --metric val_loss=0.027
av log
```

Safetensors and GGUF files are split into layers, so only changed layers are stored again. Checkpoints and arrays (`.pt`, `.ckpt`,
`.npz`, `.h5`, `.onnx`, `.bin` and similar) are split into chunks from 50 MB. Everything else, Parquet included,
is stored whole, and so is a smaller file.

`av diff --working` compares your files as they are now with the last commit, before you add them.
`av diff --staged` shows what the next commit will record. For a model in safetensors format it names the changed
layers:

```text
modified model.safetensors  64000949 -> 64000949 bytes, 6400000 stored, 90% reused
   changed layers.9.weight  F32 [1600000]
```

## 5. Try a branch

```bash
av switch -c experiment
av switch main
```

A branch lets you try something without touching your main line.

## 6. Go back

```bash
av restore --source best model.bin
av status
```

`restore` puts the tagged version of one file back. Your newer version is still in the history, because you committed
it. A change that is in no commit is never overwritten unless you add `--force`. `--source` also takes `HEAD` (the
commit you are on) or `HEAD~1` (the one before it).

To put unfinished work aside first, run `av stash`, and bring it back with `av stash pop`. Add `-u` to take new files
along. `av restore train.py` puts back the last committed version of a file. To copy the whole
repository to another folder or disk, copy the folder including `.av` and keep the file times (`cp -a`, or your file
manager).

## 7. Keep it healthy

```bash
av fsck
av stats
av gc --local --dry-run
```

`fsck` checks every stored object. `stats` shows how much space you saved. `gc --local --dry-run` shows what a
cleanup would delete, and deletes nothing. Unused data newer than 14 days is kept unless you pass `--grace`.

## 8. Add a remote later

A remote is a registry that keeps a copy of your commits. You can add one at any time:

```bash
av remote add origin https://registry.example.com
av push
```

Your whole history is sent. See [remotes](remotes.md).

Runnable versions of these steps are in [`examples/lite/`](https://github.com/leon1706-lol/Aether-Vault/tree/master/examples/lite).
