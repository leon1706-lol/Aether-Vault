# Migrating from Git LFS or DVC

Aether-Vault tracks the files in your working tree, so a Git LFS or DVC project moves over without conversion: get the real bytes onto
disk, then add and commit them. Git history is not rewritten; the first commit is a snapshot of the current tree.

## 1. Get the real files on disk

- **Git LFS**: `git lfs pull`. Until then large files are ~130-byte text pointers beginning `version https://git-lfs.github.com/spec/v1`.
- **DVC**: `dvc pull`. Until then the tracked paths named in each `.dvc` file do not exist.

## 2. Import

From the project root:

```bash
python examples/migrate-sample/migrate.py .
```

The helper refuses (exit 2, naming each file) while any LFS pointer or missing DVC output remains, writes an `.avignore` that leaves `.git`,
`.dvc` and `.dvcignore` out, then runs `av init --mode local`, `av add .` and `av commit --no-upload`. Doing it by hand is the same three
commands.

## 3. Point it at a registry

```bash
av remote add origin http://registry:8000
av login          # or put the token in .av/config as "remote_api_token"
av push
```

Large files are chunked and large safetensors files are split into layers, so the second checkpoint you commit stores only what changed
(`av diff` shows `reused_bytes` and `new_bytes`).

## What maps to what

| Git LFS / DVC | Aether-Vault |
|---|---|
| `.gitattributes` `filter=lfs` patterns | `.avattributes` (`chunk`, `no-chunk`, `no-layer-split`), see [.avattributes](avattributes.md) |
| `git lfs pull` / `dvc pull` | `av fetch` (all, one path, or one layer) |
| `dvc.yaml` stages and params | `av run start` and `av commit --metric key=value`; `av env snapshot` for the environment |
| remote storage (S3 and others) | the Aether-Vault registry; pushes queue offline and drain with `av push` |

## Try it first

`examples/migrate-sample/make_sample.py DIR` builds a small LFS + DVC-shaped tree (add `--unfetched` to see the pointer refusal) so you can
run the helper before touching a real project.
