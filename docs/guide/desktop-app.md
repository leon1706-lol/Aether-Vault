# Desktop app

The desktop app is the web UI in its own window, with a bridge to the `av` installed on the computer.

!!! note
    Installers are not published yet. Build it from `desktop/` (see its README), or use the web UI in the browser:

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
