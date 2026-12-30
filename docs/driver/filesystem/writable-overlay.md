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

## A registry's project

A folder mounted from `remote://NAME` has no local repository to take the commit. Name one with `--into`: a clone of the same
project, or an empty folder, which becomes a clone without files. Only the base commit's record is fetched.

```bash
av fs mount ./w --repo remote://imagenet --ref main --mode overlay
av fs commit ./w -m "fix labels" --into ~/imagenet-commits --push
```

A folder that holds another project is refused. What you wrote stays readable in the mount, pushed or not. The new folder
stores no credential: sign in with `av login`, or set the token with `av remote add`, before pushing from it.

See also [restore points](../restore-points.md) and [write-back](../write-back.md).
