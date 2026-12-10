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
