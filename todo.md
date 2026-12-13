# To-Do — Objectives Canvas

This is the owner's planning space, not a generated backlog. Whatever is written below is
the current objective(s) and any personal notes/context for it — read it before starting
work in this repo, and treat it as the live brief for what an AI agent should do next.
Expect this file to be rewritten or cleared out entirely as objectives change; it does not
accumulate history (that's what `development/CHANGELOG.md` and `development/Probleme.md`
are for — see `AGENTS.md`).

-----

# Main Objektive Vx.x.x:

 Optional later: `contributions/extension-listings/command.aether-vault.json` publisher sidecar
   (needs numeric GitHub id; see `docs/guard/extensions/publisher-metadata.md`).

-----

# Extra:

[![OpenSSF Best Practices](https://www.bestpractices.dev/projects/18102/badge)](https://www.bestpractices.dev/projects/18102)

-----

## Next phase: what is still slower than a competitor (2026-12-13 recapture, warm daemon)

Source: `development/BENCHMARKS.md`. Every CLI row now wins or ties (status 17.2 ms vs Git LFS 20.4, re-add 18.0 vs
19.6, commit 31 vs MLflow 54, whole fetch 41 vs Git LFS 350). Still open:

1. **`fetch whole checkpoint (Python API)`: 40 ms vs MLflow 30 ms (OK, ~1.3x).** MLflow copies a local file; av goes
   over HTTP to the Docker registry. Remaining cost is the per-call `VaultClient`/session setup: keep a warm client in
   the daemon, keyed by (url, token), dropped on config change.
2. **Run-to-run noise:** clone (360-400 ms) and push (175-245 ms) still move >20% between captures; find the source
   (Docker proxy, antivirus) and capture twice before claiming a number.

Where it wins, keep the margin: hashing 8x faster than Git LFS, 20x faster than DVC; 63% less storage after 6
fine-tune commits; clone 2x faster than Git LFS/DVC; push 5x faster than Git LFS.

-----

## Blocked by environment, not by choice

-//-

-----

### Future testing not in scope for current plans

- **A live external IdP run** (Keycloak compose overlay, or a real Okta/Entra tenant) — the
  protocol code (PKCE, JWKS verification, SAML signature/conditions) is implemented and
  tested against this server's own routes, but has not been driven end-to-end against a
  genuinely external IdP in this environment.
- **Real Kubernetes HA drill** — the Helm chart is schema-verified, not cluster-drilled.
- **Reference customers / pilot onboarding kit** — not started (a sales outcome).
- **Third-party security audit / SOC2 / staffed support rotation** — need a firm/hires.
- **Post-rebuild verification of the v1.9.0 image against the live stack** — the image builds and imports cleanly; a full run with Postgres + Redis (`av test` live-server tests) is still to do.
- **Daemon filesystem watcher (fsmonitor-style)** — deliberately deferred past v1.5.0; a
  missed event is a correctness bug, not just a slowness one. If added later it may only
  *shrink* the stat set, never replace it, gated behind a health-flag cookie test.
- **C++ inter-file batch hashing binding** (`hash_files(list[str])`) — the Python-side
  compute/apply pool over GIL-released `hash_file` gets most of this win already; revisit
  only if profiling after v1.5.0 shows it's still worth the added C++ surface.
