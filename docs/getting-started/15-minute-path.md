# From zero to a pushed checkpoint in 15 minutes

!!! note "Using AV Lite?"
    Follow [Your first AV Lite repository](../lite/first-repository.md); every step there works without a server.

Install, commit a model file, see what changed, and push to a registry. Every `av` command below is checked
against the live CLI by `tests/test_docs_commands.py`.

## 1. Install (2 minutes)

```bash
pip install aether-vault        # AV Main; this path uses a registry
av --version
```

Python 3.10 or newer. The package ships the C++ core as a wheel for Windows, macOS and Linux; `av doctor` tells you
if it is not loaded.

## 2. Make a repository (1 minute)

```bash
mkdir my-model && cd my-model
av init --mode local --yes --no-repl
```

`--mode local` needs no server: commits are stored on disk and queue for a registry you add later.

## 3. Commit a checkpoint (3 minutes)

Put a checkpoint in the folder (any file works; `.safetensors` is split per layer so only changed layers cost
storage):

```bash
av add checkpoint.safetensors
av --output json commit -m "baseline" --metric val_loss=0.52
```

Change the file (fine-tune, or edit a layer), then:

```bash
av add checkpoint.safetensors
av --output json commit -m "after fine-tune" --metric val_loss=0.41
av log
av diff HEAD~1
```

`diff` shows the semantic change (which tensors moved, by how much), not a byte diff. The second commit stored
only the changed layers.

## 4. Ask the repository what state it is in (1 minute)

```bash
av --output json status
```

Every command takes `--output json` and prints exactly one envelope (`ok`, `data`, `error`, `meta`), which is what
scripts and agents read. Exit codes are stable (`10`-`22`); `13` means the registry was unreachable and your work is
safely queued.

## 5. Start a registry and push (6 minutes)

```bash
docker run -d --name av -p 8000:8000 ghcr.io/leon1706-lol/aether-vault-engine:latest
```

The engine image bundles the API and the web UI (open `http://localhost:3000`); it needs PostgreSQL and Redis, so for
anything beyond a trial use the compose file in the repository (`docker compose up -d`). Then point the repo at it
and push:

```bash
av remote set-url origin http://localhost:8000
av push
```

Nothing is lost if the registry is down: `av push` reports `13` and the commits wait in `.av/pending_push` until it
is back.

## Where next

- [Your first repo](first-repo.md): runs, policy gates, promotion and handoff.
- [For agents](../agents/for-agents.md): the same loop through `av_sdk` and the JSON envelopes.
- [Low-memory mode](low-memory.md) if the machine is small.
