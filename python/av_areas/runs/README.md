# Area `runs`

Experiment runs, sweeps, reproducibility, environments, and reports about files and commits. Part of AV Main (`stats` is in AV Lite).

```bash
av run start "sweep 7"
av commit -m "epoch 1" --metric val_loss=0.31
av run finish
```

| Part | Holds |
|---|---|
| `area.py` | Commands, operations, the SDK methods and the routes |
| `contracts.py` | One request per operation |
| `service/` | The work: `runs`, `sweeps`, `sweep_ops`, `repro`, `env`, `reports` |
| `command/` | Options in, printing out |
| `sdk.py` | `Repo.run_start`, `run_finish`, `sweep_create`, `sweep_run`, `card`, `repro_check` |
| `server/` | `/api/runs` routes and the `runs`, `run_commits` tables |

Needs: nothing beyond the engine. A registry is optional; without one, runs are kept in `.av/`.
