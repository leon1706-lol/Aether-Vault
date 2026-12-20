# Runs and lineage

!!! info "AV Main"
    This guide needs AV Main (`pip install aether-vault` or `av edition --set main`).

```bash
av run start sweep-7                    # commits now tag run:<id>
av commit -m "epoch 12" --metric val_loss=0.31
av run finish --metric final_loss=0.29
av run list
av run show sweep-7
```

`AV_RUN_ID=<id>` joins any process's commits to a run with no integration. Child runs name a parent with `--parent <run-id>`; code
provenance (git remote, sha, dirty flag) is captured automatically when available.

## Comparing and searching

```bash
av compare runs run-a run-b           # one column each, metric deltas
av search runs --metric val_loss --direction down
av lineage link --cause-type commit --cause HASH --metric val_loss --delta 0.02
av lineage show --cause HASH
```

## The handoff

`av handoff` writes `handoff.avh`: lineage, a semantic summary of the latest change, a replay recipe, a metric trend tail and
append-only context notes. The next agent reads it to inherit intent; extend it with `av context note "..."`.
See [`.avh` v2](../agents/contracts.md).
