# Desktop app

The desktop app is the web UI in its own window, with a bridge to the `av` installed on the computer.

Installers for Windows, macOS and Linux are attached to every [release](https://github.com/leon1706-lol/Aether-Vault/releases/latest).
They are not code-signed: on Windows choose More info, then Run anyway; on macOS right-click the app and choose Open. Or use the web UI in the browser:

```bash
av webui
```

## Find your way around

The sidebar is the same on every screen. `Ctrl+B` collapses it, and the folder or registry project you work on is named at
the top.

| Group | Screens |
|---|---|
| Workspace | **Overview** (current vault, next step, figures, warnings) and **Vaults** (your folders and registry projects; create, open or clone) |
| Version control | **Repository** (changes, history, branches, sync, maintenance), Versions, Branches, Storage |
| Models | Models & Checkpoints, Weight Diff |
| Experiments | Runs, Metrics & Benchmarks, Lineage |
| Automation & quality | Improver, Regression, Policies & Reviews |
| Developer tools | Commands, API documentation |

Keys: `Ctrl+K` searches screens, vaults and commands, `Ctrl+Enter` commits, `R` refreshes, the arrow keys and `Enter` walk
tables, `Esc` closes panels and `?` lists them all.

The dot in the top bar says whether the registry answers; click it for the address, the version and the connection
settings. **Metrics & Benchmarks → Benchmarks** opens the file written by `av benchmark --save-json results.json`, and can
compare it with an earlier one.

Beyond the command forms, these have screens of their own: stash, undo (`revert`), `reset` and `reflog` under Repository;
`clone` on Vaults; starting, finishing and comparing runs; promoting a version after the policy check; reviewing and
rolling back self-edits; canaries and the promotion freeze. They act on the open folder, and are off when that folder does
not belong to the selected registry project. A browser shows the registry screens only.

- **First start:** a private account, join a Cooperation, sign in, or connect to a registry; then a PIN and "stay signed in".
- **Accounts:** switch, lock, add, sign out and remove from the switcher in the top bar; **Account** is at the bottom of the sidebar.
- **Account and Settings:** in sections: workspace, role, plan, trial days, sessions, API tokens, sign-in methods, cloud sync, license, billing,
  storage limit, support, and switches for PostgreSQL, Redis and the engine.
- **Commands:** every `av` command has a form. `Ctrl+K` finds them. A command that can change or remove data
  asks in a native window first. The bridge never runs `av owner` key commands.
  [Which screen covers which command](../reference/desktop-parity.md).
- **Admin dashboard:** for admins and developers, see the [owner and admin guide](../operations/owner-guide.md).

## AV Lite mode

The app needs the `av` command on the computer: `pip install aether-vault-lite` or `pip install aether-vault`.

With AV Lite the app opens on **Overview**. **Vaults** creates, opens and lists your folders; **Repository** adds, commits
with metrics, stashes, browses and compares history, undoes, branches, tags, merges, restores, syncs with a remote, verifies
and cleans up. It starts no Docker containers, shows no registry screens and lists only AV Lite commands. One **AV Main**
button explains what Main adds and installs it after you confirm.

## Driver screen and memory

**AV Driver** (in the sidebar) switches the Driver on and off, mounts versions, commits or discards overlay changes, and shows cache,
hardware and health. It also manages agent rules, models loaded on the GPU, paired computers, the fabric group, self-repair and
sealed jobs; each part reads its data only when you ask for it. **Driver → Quiet mode** (menu and tray) pauses background work. The **Backend** menu can stop an idle
local registry when you close the app or after 30 minutes; it is left running while other devices or jobs used it recently.
Closing the window ends the app. See [quiet mode](../driver/quiet-mode.md).
