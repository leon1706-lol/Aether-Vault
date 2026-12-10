# Remotes and sync

`origin` is the repo's own registry (`remote_url`). Add others by name:

```bash
av remote add backup https://backup.example.com
av remote list
av remote set-url origin https://registry.example.com
av remote rename backup mirror
av remote remove mirror
```

## Push, pull, fetch, clone

```bash
av push                  # drain the pending queue to origin
av pull                  # fetch the current branch and fast-forward
av fetch checkpoints/    # download one path's objects without touching the working tree
av clone https://registry.example.com my-project
```

## The offline queue

`av commit` writes locally first. `av push` uploads missing objects and refs; on a network failure the commit stays in `.av/pending_push`
and the command exits `unreachable_queued` (13), which is safe. Tags queue the same way in `.av/pending_tags`. Nothing is dropped.

## Layer-aware fetch

`av fetch PATH --layer NAME` downloads only the named safetensors layers of one file; `--all` downloads everything the HEAD tree
references. Objects already present locally are never re-downloaded.
