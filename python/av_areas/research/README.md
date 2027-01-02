# Area `research`

The four research heads (`aero`, `physics`, `math`, `quant`), causal links between changes and results (`lineage`), and search across runs (`search`). Part of AV Main.

```bash
av aero isa 11000
av physics validate --pred pred.npz --ref ref.npz --record
av search runs --metric eval_acc --direction up
```

| Part | Holds |
|---|---|
| `area.py` | Commands, operations, the SDK methods and the routes |
| `contracts.py` | One request per operation |
| `service/` | The calculations (`aero`, `maths`, `physics`, `quant`) and their operations (`*_ops`, `lineage`) |
| `command/` | Options in, printing out |
| `sdk.py` | `Repo.quant_metrics`, `quant_backtest`, `lineage_link`, `search_runs` |
| `server/` | `/api/causal-links`, `/api/search/runs` and the `causal_links` table |

Needs: the `runs` area. Each head has a pip extra of its own name; `lineage` and `search` need a registry.
