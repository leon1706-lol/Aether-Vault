# Mounts

```bash
av fs mount ./m --repo . --ref v1.2.0
av fs mount ./m --repo remote://origin --ref main
av fs mounts
av fs status ./m
av fs refresh ./m        # look the ref up again; refused while files are open
av fs unmount ./m
```

| Option | Effect |
|---|---|
| `--mode read-only\|overlay\|writeback` | What programs may do |
| `--name`, `--label k=v` | Names that work wherever a path does, also in access rules |
| `--all-versions` | Every branch, tag and commit: `branches/`, `tags/`, `commits/` |
| `--diff A..B` | Only what changed: `old/`, `new/`, `CHANGES.json` ([diff mounts](../diff-mounts.md)) |
| `--archives` | Look inside `.zip` and `.tar` files ([archives](../archives.md)) |
| `--guarantee` | [What happens when data is missing](../guarantees.md) |
| `--workload`, `--cache-limit`, `--bandwidth` | Limits and fetch-ahead for this mount |
| `--adapter dokany\|projfs\|fuse3\|kernel` | Choose the adapter; never switched silently |

## Mounts for every user

A mount is visible to you only. `--system --yes` lets every user of the computer read it. It needs an administrator (`sudo`, or
an elevated terminal on Windows), is always read-only, and does not work with the ProjFS or kernel adapters. A runtime that was
started without administrator rights has to be stopped first (`av driver stop`).
