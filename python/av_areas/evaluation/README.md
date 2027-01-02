# Area `evaluation`

What decides whether a model or a change is good enough: evaluation suites (`eval`), canaries (`canary`), branch
protection and company rules (`policy`, `promote`), the reviewer gate (`review`) and budgets (`budget`). Part of AV Main.

```bash
av policy set main val_loss "<" --baseline-ref main~1
av promote <commit> --into main      # exit 16 when the policy refuses
```

| Part | Holds |
|---|---|
| `area.py` | Commands, operations, the SDK methods and the routes |
| `contracts.py` | One request per operation |
| `rules.py` | The policy gate, the canary checks and the budget limits, each with a Lean model or tests |
| `service/` | What each group does (`suites`, `canary`, `policy`, `company`, `packs`, `review`, `budget`) |
| `command/` | Options in, printing out |
| `sdk.py` | `Repo.canary_run`, `eval_*`, `budget_*`, `review_submit` |
| `server/` | The routes of the five groups and their tables |

Policies are kept in `.av/policies.json` and work offline; everything else needs a registry.
