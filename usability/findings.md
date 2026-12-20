# Findings, round 1 (2026-12-19, simulated participants)

| Severity | Problem (participants) | Fix |
|---|---|---|
| Critical | `av restore` overwrote an uncommitted change (2, 5) | Refuses to overwrite content that is in no commit; `--force` discards it |
| Major | `av clone <folder>` silently contacted `localhost:8000` (2, 4, 5) | Folders are refused; AV Lite requires `--remote-url` |
| Major | `av diff` did not say which commits it compares (4, 5) | Names both and says uncommitted changes are not included |
| Major | Small changed files reported "0% reused" with no reason (1, 2) | `diff` and the first-repository page explain the 50 MB chunking limit |
| Major | Licence not mentioned where AV Lite is installed (1) | Stated on the install and AV Lite pages |
| Major | An older global `av` shadows the new one (3) | Install page uses a virtual environment |
| Minor | New staged files labelled "modified" (all) | Labelled "staged" |
| Minor | `log` hid metric values and the time zone (2, 4) | Shows `name=value` and UTC |
| Minor | `show` named no files (3) | Lists them |
| Minor | `av gc` help and error led to the remote cleanup (2, 3, 4, 5) | Help and error name `gc --local --dry-run` |
| Minor | `fsck` gave no next step (1, 5) | Prints how to repair |
| Minor | `restore --source` help named only hashes (1, 3) | Names tags, branches, HEAD, HEAD~1 |
| Minor | Home page: `--metrics` typo, exit codes "10–24", wrong Docker Hub name (4, 5) | Corrected |
| Minor | Unreachable `push` printed "Error:" but exited 0 (5) | Says the commits stay queued; exit code unchanged (versioned contract) |
| Minor | AV Lite page offered the Team trial although the cloud is closed (1) | Shown only once the cloud is live |
| Minor | Two pages disagreed about `.av/actions.jsonl` (3) | Corrected |

Not changed: `av commit -a` and `av restore FILE` without `--source` are Git habits, not promised; authors default to
`anonymous` (`AV_AUTHOR` sets it); `av diff` has no working-tree comparison (now said plainly).

# Findings, round 2 (2026-12-19, five new participants, same personas)

| Severity | Problem (participants) | Outcome |
|---|---|---|
| Critical | `av stash pop` / `apply` overwrote a newer unsaved edit (1) | Fixed: same rule as `restore`; `--force` discards |
| Major | A folder copied with `cp -r` reads as modified (1) | The clone message and docs say to keep file times; fixed later: content is compared |
| Major | No diff of unsaved edits against the last commit (5) | Fixed: `av diff --working` |
| Major | No copy of a repository to a folder or bucket without a registry (4, 5) | By design; folder copy is documented |
| Major | Commercial licence and small-company exception are unreviewed drafts (2, 3, 4) | Owner's legal work; unchanged here |
| Major | Free plans list server features beside "Install AV Lite" (5) | Pricing says they need AV Main |
| Minor | Refusal did not suggest `av stash` (2, 5) | It does now |

Left as minor: `av stash` prints "Staged [CODE]", `av push NAME` is not Git's form, the gc dry run does not name what it kept,
`av doctor` warns about another Python's launcher (true on this machine).

# Findings, rounds 3 and 4 (2026-12-19)

| Severity | Problem | Outcome |
|---|---|---|
| Critical | `merge`/`pull` overwrote untracked files; `rm` deleted edits; `stash` dropped edits made after `add` | Fixed |
| Critical | `merge --resolve`/`--continue`/`--abort` overwrote hand edits | Fixed: refused without `--force` |
| Major | `status` hid edits made after `add` and never mentioned a merge | Fixed |
| Major | A folder where a file had to go crashed a switch halfway | Fixed: named before anything changes |
| Major | Hand-resolving a conflict was impossible | Fixed: `av add` resolves |
| Minor | No conflict markers; no `switch`, `checkout -b`, `commit -a`, `stash -u`; `stash` skips deletions | By design or left open |
| Minor | `av add`, edit back, `av rm` drops the added version; `stash pop` restores the latest content only | Left open |

# Findings, round 5 (2026-12-20, one new participant)

| Severity | Problem | Outcome |
|---|---|---|
| Critical | A version added and then edited back was dropped by `stash pop` and `rm` | Fixed |
| Major | `commit` and `checkout` were allowed in the middle of a merge and left it stuck | Fixed: refused |
| Major | `touch` or `cp -r` makes a file read as modified | Fixed: same-size files are compared by content |
| Minor | `reset --hard` kept the merge open; `merge --abort` left files reading as modified | Fixed |

# Findings, round 6 (2026-12-20, one new participant)

No unsaved work was destroyed.

| Severity | Problem | Outcome |
|---|---|---|
| Major | `stash pop` replaced a newer committed version without saying so | Fixed: refused without `--force` |
| Minor | `rm --cached` drops a version that was only added; unrelated edits block a merge; no conflict markers | Left open |

# Follow-up (2026-12-20)

The items left open above are fixed: `switch`, `checkout -b`, `commit -a`, `restore` without `--source`,
`merge --markers`, `stash -u` and stashed deletions, `rm --cached` keeping an added version, and merges that leave
unrelated edits alone. `push NAME` works, the dry run says what it kept, and `av config --author` replaces `anonymous`.
Not re-run with participants. Still the owner's: the licence drafts. By design: no copy to a folder or bucket without a
registry.
