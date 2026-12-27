# Writable overlay

```bash
av fs mount ./w --repo . --ref main --mode overlay
# edit files with any program
av fs diff ./w
av fs commit ./w -m "fix labels" --branch cleanup
av fs discard ./w --yes
```

The commit underneath never changes. Changes are journaled before they are acknowledged and survive a crash or restart. A
large file is copied 1 MiB block by block as it is written, not as a whole. `commit` uses the same writer as `av commit` and
never touches your index. It is refused if the branch moved since the mount. Committing to the checked-out branch needs a
working folder without uncommitted changes, which then follows the commit. `--temporary` discards the changes on unmount.

See also [restore points](../restore-points.md) and [write-back](../write-back.md).
