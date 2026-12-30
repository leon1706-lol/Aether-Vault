# Plugin security

## What is checked

- The store index is signed (ed25519) and expires; an older or expired index is refused.
- Only the listed files are installed, each checked against its hash, without building anything.
- A plugin cannot bring packages with the names of AV's own.
- Before installing, AV shows publisher, label, licence and permissions and asks.

## How a plugin runs

A source or destination plugin from others runs in its own process with an empty environment and a private temporary
folder, and gets only the connection you approved for it. `--isolate docker` on the migration runs it in a container
where Docker is available.

A connection is handed over only when the plugin's manifest names its kind under `permissions.connections` and its
address under `permissions.network`: a host name, `*.example.com` for the names below it, or `*` for a server only you
know. What the sign-in itself may do is decided by the service that issued it; give a plugin a read-only one where the
service offers that. AV does not issue short-lived tokens.

**This limits mistakes and leaks. It is not a sandbox against malicious code that runs as your user.** Install a Public
plugin only if you trust its publisher.

Framework and workflow plugins are imported by your training code, so they are installed into your Python environment
and are not isolated; `av plugin install` says so.
