# Sync and cutover

While a team still works in the old tool, a finished migration can be kept current.

```bash
av migrate sync mig_1a2b3c4d                 # fetch what is new
av migrate sync mig_1a2b3c4d --watch 30      # every 30 minutes, until stopped
av migrate sync mig_1a2b3c4d --two-way       # and send back what is new here
av migrate sync mig_1a2b3c4d --on-secret redact   # if what is new holds a password or key
av migrate history mig_1a2b3c4d              # every round, conflict and decision
av migrate cutover mig_1a2b3c4d              # one last round and check, then stop reading the source
```

## What decides

Each branch and tag is compared with what both sides held after the last round. Only the source changed: it comes
here. Only you changed: nothing happens, or with `--two-way` it goes there. Both changed: `--conflicts` says what to do.

| `--conflicts` | Result |
|---|---|
| `branch` (default) | Yours stays; the source's is put on `sync-conflict-...` |
| `source` | The source's is taken; yours is kept on `sync-conflict-...` |
| `av` | Yours stays; with `--two-way` it is sent and the source's is kept here |
| `ask` | Nothing moves; you are told each round |

Nothing is replaced without being kept, a deleted branch leaves its commits on a `sync-conflict-` branch, and a
deleted file does not come back without a new edit. The rule is proven in Lean (`SyncDecision`). A bucket has no
history to merge, so there the decision is made file by file.

Files that are checked out follow the branch. A local change in the way stops that branch and is named.

## Two-way

For Git (a folder on this computer), the Hugging Face Hub and buckets read without object versions. Every write names
the value it replaces, so a change made there in the meantime stops the round instead of being overwritten. A Git
branch that is checked out with changes is not written. Branches you make after the migration stay here.

## Cutover

`av migrate cutover` runs a last round, checks everything again and lists files that still name the old place. It
changes nothing in the source; switching the old tool off is yours to do.
