# Desktop app

The desktop app is the web UI in its own window, with a bridge to the `av` installed on the computer.

Installers for Windows, macOS and Linux are attached to every [release](https://github.com/leon1706-lol/Aether-Vault/releases/latest).
They are not code-signed: on Windows choose More info, then Run anyway; on macOS right-click the app and choose Open. Or use the web UI in the browser:

```bash
av webui
```

- **First start:** a private account, join a Cooperation, sign in, or connect to a registry; then a PIN and "stay signed in".
- **Accounts:** switch, lock, add, sign out and remove from the switcher in the top bar.
- **Account screen:** workspace, role, plan, trial days, sessions, API tokens, sign-in methods, cloud sync, license, billing,
  storage limit, support, and switches for PostgreSQL, Redis and the engine.
- **Commands:** every `av` command has a form. `Ctrl+K` opens the command palette. A command that can change or remove data
  asks in a native window first. The bridge never runs `av owner` key commands.
  [Which screen covers which command](../reference/desktop-parity.md).
- **Admin dashboard:** for admins and developers, see the [owner and admin guide](../operations/owner-guide.md).

## AV Lite mode

The app needs the `av` command on the computer: `pip install aether-vault-lite` or `pip install aether-vault`.

With AV Lite the app opens on the **Repository** screen: choose a folder, initialize it, add, commit with metrics,
browse history, compare commits, branch, tag, merge, restore, sync with a remote, verify and clean up. It starts no
Docker containers, shows no registry screens and lists only AV Lite commands. One **AV Main** button explains what Main
adds and installs it after you confirm.

`av stash`, `av reflog`, `av reset`, `av revert` and `av config` stay in the terminal.
