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
| `service/` | `settings`, `staging`, `history_view`, `compare`, `rewind`, `tags`, `remotes`, `upkeep` |
| `command/` | Options in, printing out |

The one commit writer (`av_engine/commitpath.py`) and the one restore path (`av_engine/materialize.py`) stay in the
engine. Needs: nothing from other areas.
