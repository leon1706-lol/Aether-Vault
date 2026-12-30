# Coming from Git LFS or DVC

```bash
av migrate .
```

`av migrate` reads the Git history together with its LFS objects and DVC data, shows a plan, asks, copies and checks every
file. Each commit keeps its author, time and message. The source is not changed. It is part of AV Lite.

Before you start, have the content on disk: `git lfs fetch --all` for LFS, `dvc fetch --all-commits` for DVC. Anything that is
missing is named in the report, and the migration is not called finished.

To move into another folder: `av migrate ./project --into ./moved`, then `cd moved` and `av checkout main`. To keep using the
old commands while files are stored in AV, see [keep your commands](../integrations/keep-your-tools.md). The full walk-through
is [your first migration](../integrations/migrate.md).

Files arrive with the bytes Git stores. If Git converted line endings on checkout (`core.autocrlf`, common on Windows), the
files AV writes keep Git's own line endings.

## By hand, without the history

If you only want the current files as one new commit: `git lfs pull` and `dvc pull`, then `av init`, `av add .` and
`av commit`.

## Point it at a registry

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

`python examples/migrate-sample/make_sample.py DIR` builds a small project with an LFS file and a DVC table
(`--unfetched` leaves the LFS content out), so you can run `av migrate DIR --into OTHER` before touching a real project.
