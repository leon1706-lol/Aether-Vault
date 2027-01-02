# Area `agents`

An agent that improves itself, and the brakes on it: improver versions with self-edit proposals and their own gate
(`improver`), tasks and plans (`task`, `plan`), what was learned (`strategy`, `lessons`, `blackboard`, `critique`),
context memory (`context`), the snapshot for the next agent (`handoff`), tool manifests (`tools`), the project
freeze (`freeze`) and `incident`. Part of AV Main.

```bash
av improver register --code agent.py
av improver policy set main --require-review
av improver promote                  # exit 19 until someone else reviews it
av freeze on --reason "looks wrong"  # promotions and self-edits stop, exit 18
```

| Part | Holds |
|---|---|
| `area.py` | Commands, operations, the SDK methods and the routes |
| `contracts.py` | One request per operation |
| `rules.py` | What a plan document should hold |
| `service/` | `improver`, `change_sets`, `promotion`, `planning`, `knowledge`, `context`, `handoff`, `tools` with `manifest`, `freeze`, `incident` |
| `command/` | Options in, printing out |
| `sdk.py` | `Repo.improver_*`, `freeze_*`, `plan_*`, `critique_*`, `lessons_*`, `blackboard_*`, `strategy_add`, `context_note`, `tool_manifest_set` |
| `server/` | The routes and their ten tables |

The freeze check itself is in `av_engine/freeze.py`, because other areas need it too. Notes, gate rules and tool
manifests are local files and work offline; everything else needs a registry.
