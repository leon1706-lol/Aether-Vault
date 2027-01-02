# Area `sandbox`

Runs a command under rules (`av sandbox`), replays an agent's recorded decisions (`av replay-actions`) and shows what
runs (`av sandbox queue`, `av scheduler queue`). Part of AV Main; it becomes `compute` in V1.18.0.

```bash
av sandbox run --driver docker --improver <id> -- python train.py
av sandbox queue
```

| Part | Holds |
|---|---|
| `area.py` | Commands, operations, the SDK methods and the routes |
| `contracts.py` | One request per operation; the job itself is `av_core/jobs.py` |
| `adapters/` | One driver per backend: `local`, `docker`, `kubernetes`, `slurm` |
| `service/` | `jobs`, `replay` with `replay_policy`, `queues`, job `ids` |
| `command/` | Options in, printing out |
| `sdk.py` | `Repo.sandbox_run`, `sandbox_status` |
| `server/` | The routes of jobs, action logs and the scheduler queue, and their two tables |

The `local` driver is a plain process on this computer, not a sandbox.
