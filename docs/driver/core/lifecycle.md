# Lifecycle

| State | Meaning | Processes |
|---|---|---|
| Not installed | No `av_driver` package | none |
| Installed, inactive | `av driver enable` not run | none |
| Active, not needed | Enabled, nothing mounted | none |
| Working | Something mounted or transferring | the runtime, and a small watchdog while mounted |
| Off | `av driver off` | none, also after a restart or update |

`av driver start`, `stop` and `restart` act on the runtime; normally you never need them. Start at login is opt-in:
`av driver configure --start-at-login` (`--no-start-at-login` undoes it).
