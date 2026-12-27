# The daemon

An optional resident process that keeps the C++ core and repo state warm so repeated commands start fast. Since V1.6.0 it auto-spawns by
default; it changes no output or exit-code shape.

```bash
av daemon status
av daemon stop
av daemon restart
```

| Setting | Effect |
|---|---|
| `AV_NO_DAEMON=1` | never consider the daemon, for this invocation |
| `AV_DAEMON=0` | use an already-running daemon but never auto-spawn |
| `AV_DAEMON_TRIM_SECS=5` | trim the resident process's memory sooner |

A `commit` is idempotent: if the daemon's reply is lost, the retry gets the recorded result instead of a second commit (and if
nothing can be confirmed but the branch moved, `av` exits 15 and asks you to check `av log`).

Commands accelerated: `add`, `status`, `commit`, `push`, `fetch`, `unstage`, `log`, `diff`, `context`, `run`. The wire format is a 4-byte
big-endian length followed by a JSON payload, with a size cap; the framing is specified in Lean (`DaemonProtocol.lean`) and its decoder
refuses oversized, truncated and malformed frames. See `development/architecture.md` for the full contract.

## AV Lite

AV Lite does not start the daemon by itself. Opt in with `AV_DAEMON=1` or by running `av daemon start`;
`av daemon stop` ends it. AV Main starts it automatically, as before.

## Quiet mode

While [quiet mode](../driver/quiet-mode.md) is active the helper process ends and is not started again; commands run without it.
