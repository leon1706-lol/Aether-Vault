# `vault`

The repository itself: history, branches, tags, sync, files and their upkeep. AV Lite.

```
av add data/
av commit -m "first"
av show HEAD
av revert HEAD
av gc --local --dry-run
```

| Part | Holds |
|---|---|
| `area.py` | Commands and operations |
| `contracts.py` | One request per operation |
| `service/` | `settings`, `staging`, `commit`, `log`, `history_view`, `compare`, `branches`, `switching`, `stash`, `publish`, `cloning`, `pulling`, `merging`, `fetching`, `repository`, `rewind`, `tags`, `remotes`, `upkeep` |
| `command/` | Options in, printing out |
| `sdk.py` | `Repo.status`, `add`, `commit`, `push`, `fetch`, `checkout`, `log`, `compare`, tags and the rest |
| `server/` | The registry's routes for objects, commits and refs, and their four tables |

The one commit writer (`av_engine/commitpath.py`) and the one restore path (`av_engine/materialize.py`) stay in the
engine. Needs: `evaluation` (a merge asks the branch's policy first).
