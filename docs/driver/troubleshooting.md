# Troubleshooting

`av driver doctor` checks seven areas (repository, remote, permissions, cache, filesystem adapter, runtime, modules) and
names the next step. `--fix` clears stale mounts and partial files. `av driver logs` shows the runtime's log.

| Symptom | What to do |
|---|---|
| Exit 28 `driver_required` | `av driver enable` (or `av driver on`); the message says which |
| Exit 29 `mount_failed` | Use an empty folder of your own, outside `.av` and the repository; check `doctor` |
| Reads fail with an input/output error | The data is missing and the remote unreachable, or a hash did not match; see the log |
| A name cannot be shown on Windows | Mount with `--rename-conflicts`; the commit is not changed |
| Linux: `fusermount3` not found | Install the `fuse3` package of your distribution |
| Linux: other users cannot see the folder | That is the default; sharing needs `user_allow_other` in `/etc/fuse.conf` |
| Linux with SELinux: a service is refused access | FUSE folders carry one label for all files; allow it in the service's policy |
| Reading is slow | `av fs why FILE` explains the last slow reads |
| A read or listing looks wrong, or the runtime crashes in a mount | `av driver configure --set core=python`, restart the mount and report it; `core=auto` goes back |
| A mount is gone and nobody unmounted it | `av driver logs`: the runtime writes why it stopped (idle, switched off, the session ending), and the watchdog writes why it ended one |
| The Driver keeps crashing | After three crashes it starts in [safe mode](safe-mode-and-repair.md) |
