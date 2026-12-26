# Writing a module

Modules are listed in `av_driver/core/modules.py`; only modules in the package are loaded, never third-party ones. Each entry is
a `Module` with:

| Part | Meaning |
|---|---|
| `name`, `title` | What `av driver enable` and the app show |
| `version` | The Driver's version: modules ship with it |
| `requires` | Modules switched on together with it |
| `capabilities` | What it offers, in a few words |
| `service`, `start()`, `stop()` | Optional class with `tick()` and `stop()` that the runtime runs for background work |
| `probe`, `health()` | Optional function returning what is wrong, one sentence each; `av driver doctor` shows them |

To add one: add it to the list, keep its decisions as pure functions in `rules/` with a Lean model, give it a probe if it can
break, and test that the Driver works with it off. To contribute one, open a pull request against this repository.
