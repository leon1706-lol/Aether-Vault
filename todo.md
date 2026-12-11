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

## When the new PC arrives (docs/getting-started/new-machine.md)

- `av migrate import` then `av migrate verify`, open Claude Code at the new path and check memory loads.
- `av test --workers auto` full run, then `av benchmark`.
- Workstation compose stack from `docker/workstation.env.example`.

-----

## Next phase: where Aether-Vault lost the 2026-12-11 benchmark capture

Source: `development/BENCHMARKS.md` (warm daemon, median of 3, RTX 5080 workstation; `av benchmark`
rewrites that file and the README/docs tables). Worst first; every number is av vs the best real competitor.

1. **No-op `status` / re-add, ~4.5x slower than Git LFS** (82-87 ms vs 18-19 ms, 60 files). Still the open
   Perf #4: a warm `status` should be a stat-only walk answered by the daemon, so find where the 80 ms goes
   (launcher round trip, index load, per-file hashing fallbacks) before touching anything else.
2. **`fetch whole checkpoint`, ~14x slower than MLflow** (398 ms vs 28 ms; Git LFS 329 ms). MLflow only copies
   a local file, so part of this is unfair, but Git LFS shows the floor is ~330 ms: profile the fetch path
   (request setup, chunk verification, `_materialize_tree` writes) and cut the per-object round trips.
3. **`commit`, ~3.8x slower than MLflow and DVC** (198 ms vs 52-57 ms). av uploads during commit while they only
   write locally; make the upload a background queue so commit returns at local-persist time and `push` drains
   it, without breaking the single commit path or the offline-queue guarantee.
4. **`add` (60 files), ~2.1x slower than Git LFS** (636 ms vs 299 ms). Check the stage worker pool and the
   per-file CDC cost on the small files in the mixed fixture; hash small files inline instead of pooling them.
5. **`fetch single layer` (327 ms) is barely faster than the whole file (398 ms)** even though it moves a
   quarter of the bytes: the fixed per-request cost dominates, so batch the layer manifest and object requests.
6. Smaller: `init` is 364 ms (fine against Git LFS, 777 ms, but it is pure startup cost) and `gc` takes 330 ms
   for 20 objects; neither loses a comparison today.

Where it wins, keep the margin: hashing 6-32x faster than Git LFS, 63% less storage after 6 fine-tune commits,
cold clone 2.6x faster than DVC, push 3.7x faster than Git LFS.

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
