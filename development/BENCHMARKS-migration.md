# Migration benchmarks

Measured by hand; `av benchmark` does not write this file.

2026-12-29, 9950X3D / 32 GB, Windows 11, Git source made with `git fast-import` (200 files, one changed per commit),
full verification and certificate. One run each.

| Commits | Plan | Run | Peak memory (av and git) |
|---|---|---|---|
| 1,000 before the change | 21 s | 142 s | 161 MB |
| 10,000 | 4 s | 164 s | 261 MB |
| 50,000 | 13 s | 854 s in all | 418 MB |

Other large cases, same PC and day (folder source, one run each):

| Case | Time | Peak memory |
|---|---|---|
| 1,000,000 small files, one revision | 3 h 55 min | 3,970 MB |
| 200 GB in 20 sparse files | 29 min | 76 MB |
| 50,000 small files: `av add` and `commit` | 49 s | 160 MB |
| 50,000 small files: migration | 13 min | 241 MB |

Memory does not grow with bytes or history length. It does grow with the number of files in one revision, about 4 KB each,
most of it in AV's own commit format (the whole tree is held while committing). A migration of many small files is far
slower than `av add`: each file is copied, hashed, scanned, published and read back. Not syncing the temporary download
saved about 10%; the million-file run above was made before that.

The two adapters that need no server, same bytes (2,000 files of 4 KB, `scripts/bench_migration.py`, 2026-12-29):

| Adapter | Time with full checking | Share spent checking | Stored per source byte |
|---|---|---|---|
| Git (2,000 commits) | 29.5 s | 17% | 1.02 |
| Folder (one snapshot) | 11.5 s | 30% | 1.00 |

Adapters that need a server or an account are not timed: their speed is the service's.

The gate is 10,000 commits under 5 minutes and under 500 MB. The first version started a `git` process for every
revision and file and kept every commit's file list during the final check (1.3 GB).
