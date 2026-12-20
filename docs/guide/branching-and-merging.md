# Branching and merging

```bash
av switch -c experiment         # create and switch (also: av checkout -b experiment)
av commit -a -m "try lr 1e-4"   # -a takes every changed or deleted tracked file
av switch main                  # `av checkout <hash>` goes to a commit (detached HEAD)
av merge experiment             # three-way merge of the flat trees
```

Edits you have not committed do not block a merge or pull unless it changes the same file. A staged change does.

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

To combine two versions of a text file by hand, ask for conflict markers, edit, and `av add` the result:

```bash
av merge --markers              # or `av merge experiment --markers` straight away
av add train.py
av merge --continue
```

Only the regions both sides changed are marked; without `--markers` a conflicting merge changes no file. Binary files
and large files get no markers: pick a side with `--resolve`. Editing a file and running `av add` works without markers
too: the added version is the resolution. `av status` shows
what is still conflicting. `--resolve`, `--continue` and `--abort` refuse to overwrite an edit that is in no commit
(`--force` overwrites it), and `av stash` waits until the merge is finished.

Both versions of every conflicting file stay restorable from history.
