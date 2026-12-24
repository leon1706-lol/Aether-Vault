# Concepts

## Editions

AV Lite and AV Main are one engine with one repository format. AV Lite is the local part; AV Main adds the registry
server, research tools, runs, policies and enterprise administration. A repository records its format number (1 today),
so an older `av` refuses to write to a format it does not know (exit code 25). See [Editions](../reference/editions.md).

## Commits and trees

A commit records a flat **tree**: every tracked path maps to a content hash (and, for large files, to its layers or chunks), plus the
message, author, timestamp, parents, tags and metrics. Commits are JSON files under `.av/commits/`; the hash covers the canonical bytes,
so a commit is tamper-evident. Commits can be signed (ed25519) with `av registry keygen`.

## Content addressing and dedup

Objects live under `.av/objects/<hash[:2]>/<hash[2:]>` and are written once. Staging splits artifacts so a small change moves a small
amount of data:

- **safetensors** and **GGUF** files are split per tensor (**layers**), so changing one layer stores one layer.
- **opaque checkpoints** (`.pt`, `.pth`, `.ckpt`) use **content-defined chunking** (CDC, a gear hash): cut points depend only on the bytes
  around them, so inserting data shifts only nearby chunks. The cutter is specified in Lean and checked against the C++ in the test suite.
- everything else is stored whole, or **pointer-tracked** when above the LFS threshold (`av config`).

`.avattributes` forces or suppresses chunking and layer-splitting per path. See [avattributes](avattributes.md).

## Refs, tags and the reflog

Branches are files under `.av/refs/heads`, tags under `.av/refs/tags` (immutable unless `--force`; annotated tags add an object). Every ref
move goes through one function that appends to the **reflog**, so `av reset` can never lose work: `av reflog` shows where HEAD and each
branch pointed, newest first. Revisions accept `HEAD~N`, `HEAD^`, `BRANCH~2^2`, tag names, and unambiguous hash prefixes (an ambiguous
prefix is refused, never guessed).

## Runs and metrics

`av run start` groups commits under a run; metrics ride on commits (`--metric val_loss=0.03`) and feed `av compare`, policies and the
`.avh` handoff. See [Runs and lineage](runs-and-lineage.md).

## Offline first

`av commit` always succeeds locally. `av push` drains `.av/pending_push`; if the registry is unreachable the work stays queued and the
command reports `unreachable_queued` (exit 13), which means safe. See [Remotes and sync](remotes-and-sync.md).

## Mounts

With AV Driver, one commit can be shown as an ordinary folder, called a mount. It never changes while mounted; editable mounts keep
changes in an overlay until you commit them. See [mounts](../driver/filesystem/mounts.md).
