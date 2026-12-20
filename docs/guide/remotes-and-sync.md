# Remotes and sync

Works in AV Lite and AV Main; hosting a registry needs AV Main. A token is never sent over plain `http` to another
computer unless you allow it for that remote with `av remote set-url NAME URL --allow-insecure-auth`. `av doctor` lists
the remotes that do.

Both transfers resume: a push asks the registry what it already has, and a download continues from the byte where it
stopped. Every received commit and object is checked against its hash before it is stored.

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

## Registry and release architecture

```mermaid
graph TD
    CLI("av_cli")
    PendingQ("pending_push queue")
    WebUI("Web UI<br>(localhost:3000)")

    subgraph Remote [Dockerized Remote Registry]
        FastAPI("FastAPI Server<br>(upload/download · commit and ref sync ·<br>dashboard API · admin GC · optional token gate)")
        Redis("RedisBloom Cache<br>(O(1) existence checks)")
        DB("PostgreSQL<br>(Merkle trees · project-scoped branches · metrics)")
        Storage("Persistent Volume<br>(deduplicated model and dataset chunks)")

        FastAPI -- "checks if object exists" --> Redis
        FastAPI -- "writes trees and commits" --> DB
        FastAPI -- "streams large chunks, mark-and-sweep" --> Storage
    end

    CLI -- "push: objects, trees, refs (+ bearer token if protected)" --> FastAPI
    CLI -- "checkout: downloads missing objects" --> FastAPI
    CLI -- "clone/pull: discovers projects, fetches history" --> FastAPI
    CLI -- "fetch: objects/layers for one path, working tree untouched" --> FastAPI
    CLI -- "gc: triggers remote garbage collection" --> FastAPI
    CLI -- "RSI control plane: server-authoritative, scoped-token enforced" --> FastAPI
    PendingQ -- "retried by av push" --> FastAPI
    WebUI -- "commits, refs, metrics, per-layer hashes" --> FastAPI

    PyPI("PyPI<br>(pip install aether-vault · release.yml on tag push)")
    GHCR("GHCR<br>(aether-vault-engine: :latest on tag push, :edge on every push to master)")
    CLI -- "update: checks latest version" --> PyPI
    CLI -- "update --docker: pulls latest image, restarts local backend" --> GHCR
```

One registry serves any number of repos: each repo has its own `project_id`, while the object store is deduplicated across all of them.
