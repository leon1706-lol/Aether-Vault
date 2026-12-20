# Teamwork, storage and evidence

!!! info "AV Main"
    This guide needs AV Main (`pip install aether-vault` or `av edition --set main`).

Which of these a workspace has depends on its [plan](../pricing.md). A self-hosted workspace without a plan has all of them.

## Comments and alerts

```bash
av comment add 1a2b3c "why did val_loss jump? @ann"
av comment list
av comment feed
av alerts add --help       # failed run, metric change, budget or storage; email, Slack or Teams
av alerts test ID
```

## Trash

```bash
av project delete NAME
av branch delete NAME --remote
av trash list
av trash restore ID
```

Deleted projects and branches can be restored for 30 days (Enterprise: 180). The default branch and frozen projects cannot be
deleted.

## Ask about your history

```bash
av ask --setup claude          # or: --setup local --url http://localhost:11434/v1 --model NAME
av ask --show "which run was best?"     # prints what would be sent, sends nothing
av ask "why did val_loss jump?"
```

It runs on your computer with your own key or a local model. Weights and datasets are never sent, and every commit it cites is
checked to exist.

## Your own storage

```bash
av storage connect      # S3-compatible or Azure
av storage test
av storage migrate
av storage cold --help  # move old files to a cheaper class
```

Uploads are hash-checked. Migration can be resumed and deletes nothing until the copy is checked.

## Evidence, public page, savings

```bash
av compliance export     # signed ZIP: audit chain, lineage, approvals, access list
av compliance verify FILE
av page publish          # lineage and metrics of this model, no files; av page withdraw
av stats --savings
```

The evidence pack is evidence, not a certification.
