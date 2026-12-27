# Provenance and receipts

`av fs provenance FILE` says which commit, object and pieces a mounted file came from and which were verified; it downloads
nothing. `av fs receipt ./m --output-file r.json --sign --repo .` writes what the mount served; `av fs receipt verify r.json`
checks it. A receipt says what was handed out, not what a program did with it.

## Store a receipt with a run

```bash
av fs receipt ./model --attach-run train-7
```

AV Main only. The receipt is committed as `receipts/train-7.json` under that run, so it shows in the run's lineage. It goes to
the branch `receipts-train-7`, which starts at the mounted commit, so the branches you work on do not move. The mount must be
of a local repository.
