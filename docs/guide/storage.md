# Storage and compression

Aether-Vault keeps file contents in `.av/objects`, one file per object. An object's id is the sha256 of its **raw** bytes, so
two copies of the same data are stored once.

## What gets smaller

| Data | Effect |
|---|---|
| Layers of a `.safetensors` checkpoint that did not change | Stored once, however many commits refer to them |
| Unchanged pieces of a large file split into chunks | Stored once |
| bf16 weights, 1 MiB or more | About 1.4x smaller with compression |
| fp32 weights, 1 MiB or more | About 1.17x smaller with compression |
| Already compressed or random data | Left as it is |

## Compression

Compression is **optional and off by default**. It costs a little time on `av commit`, so turn it on where the disk or
transfer saving is worth it. When on, objects of 1 MiB or more are stored compressed (zstd, with the bytes of each
number grouped first); an object stays raw when compression would save too little.

```bash
av config --compression on              # this repository (av init/clone --compress set it from the start)
av commit -m "epoch 3" --compress       # one command: commit, push, pull, fetch, checkout, merge, watch
AV_COMPRESS=1 av commit -m "epoch 3"    # one process or shell
av gc --compress                        # compress what a repository already holds
av gc --decompress                      # store everything as raw bytes again
```

A command's `--compress/--no-compress` wins over `AV_COMPRESS`, which wins over the repository setting.

An `av` older
than v1.13.0 cannot read a compressed local store: run `av gc --decompress` before going back.

## The registry

With compression on, uploads and downloads travel compressed when the registry supports it. The registry checks the
hash of the decoded bytes. It keeps objects raw on its own disk unless the operator sets `AV_SERVER_COMPRESS=1`; clients
see the same bytes either way, and quotas count the raw size.

## Freeing space on the registry

`av gc` without flags asks the registry to delete objects that no commit refers to. See
[the daemon](daemon.md) and [remotes and sync](remotes-and-sync.md) for how objects move between machines.

## Checking and cleaning (AV Lite and AV Main)

```bash
av fsck                      # rehash every object, check commits, branches and tags
av gc --local --dry-run      # what a cleanup would delete
av gc --local                # delete objects nothing refers to (older than 14 days)
```
