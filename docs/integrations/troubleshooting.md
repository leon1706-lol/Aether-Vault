# When a migration stops

Every failure says what happened, what is safe and the command to run next. The source is never changed.

| You see | Meaning | Do |
|---|---|---|
| Exit code 30, "secrets" | Files hold keys or passwords | `av migrate resume ID --on-secret exclude` (or `redact`, `import`) |
| Exit code 30, items failed | Some files could not be copied | `av migrate report ID`, then `av migrate resume ID` |
| Exit code 15 | A wrong address or option | Read the message; `av migrate sources` lists what exists |
| Exit code 31 | A plugin was refused | `av plugin doctor` |
| The source changed meanwhile | The plan no longer fits | `av migrate resume ID --if-source-changed pin` or `include` |
| Not enough space | The run paused | Free space, then `av migrate resume ID` |

```bash
av migrate status
av migrate report ID --explain PATH    # why this file was copied, changed or left out
av migrate rollback ID                 # take a finished migration back
av support-bundle                      # diagnostics without secrets
```
