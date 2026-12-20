# Branching and merging

```bash
av branch experiment            # create
av checkout experiment          # switch (or a commit hash for a detached HEAD)
av commit -m "try lr 1e-4"
av checkout main
av merge experiment             # three-way merge of the flat trees
```

## Merge semantics

The merge is three-way over trees, against the **merge base** (the nearest common ancestor):

- a path changed on one side only takes that side's value;
- the same change on both sides is not a conflict;
- different changes to the same path conflict (exit 14, `merge_conflict`), including delete-versus-modify;
- the result never invents a path that exists on neither side, and the conflict decision is symmetric in the two sides.

These rules are theorems in `formal/AetherVaultFormal/Merge.lean` and `MergeBase.lean`, and the Python is tested against the model.

## Undoing

```bash
av revert HEAD~1                # record a new commit that undoes one
av revert HEAD~1 --no-commit    # stage the inverse without committing
av reset --soft HEAD~1          # move the branch only
av reset --mixed HEAD~1         # also unstage (the default)
av reset --hard HEAD~1          # also restore the working tree
av reflog                       # find where you were
```

## Tags

```bash
av tag v1 -m "first release"    # annotated
av tag --list "v*"
av tag -d v1
av show v1                      # the commit a tag points at
```

## Resolving a conflict file by file

When both branches changed the same file, `av merge` stops with exit code 14 and lists the files.

```bash
av merge experiment
av merge --resolve train.py --ours        # or --theirs
av merge --continue                       # commits the merge
av merge --abort                          # or go back to before the merge
```

To combine both versions by hand, edit the file and `av add` it: the added version is the resolution. `av status` shows
what is still conflicting. `--resolve`, `--continue` and `--abort` refuse to overwrite an edit that is in no commit
(`--force` overwrites it), and `av stash` waits until the merge is finished.

Both versions of every conflicting file stay restorable from history.
