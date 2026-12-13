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
## Main gopasl next phase in combination with the above mentioned:
- also check out the terrax.app webpage and make and aether-vault.app webpage for this project in the same style also chenge the changelog entrys of this project to matche its confentions and use an subagent heiku or sonnet to compresse
thecurrent change log and problem md. the problem md shopudl also be shown on the webpasge and it all shoudl auto update with every tag relaase and be written in clean non bloat language like it is there 
- also clear up the publicly suported docker images into one big one to download and pull and remove the backwards compatabiöety to the older ones since the project as of right now doasnt have any users exept me
- chekc that my aether-quant project which uses this still works after the docker image clearup
- aslo add a cler strucktured every pahse updated part to the aether-vualt wiki in github by creating it first and aoutilining everyhting
- also merge all the pull requests form dependobots passing and fix them to main branch so that not so many usles branches exist
- also go too sequretys and qualetys tab and fix all the vualnerabiletys and securety issues fouund and outlined trhere 
A.a webui will be an downloadable destop app also for linux windows and mac included in the tag for auto push and updates
A.b also the project will have a way to automaticly update all stale refrences too numbers and benchmakrs over the cli commands with sdometihing like av docs 
A. Core VCS / artifacts → 10
Stable chunk boundary golden tests across OS/file sizes for all default CHUNKABLE_EXTS
Always-on machine-readable dedup/reuse fields in every semdiff + .avh
Merge conflicts always include run IDs + copy-paste remediation (JSON + human)
av restore / checkout: zero silent partial success; corrupt state always fails closed
Pack or multi-object fetch batching for large trees (fewer round-trips)
Official migration guide Git-LFS/DVC → AV with one sample repo
B. Performance → 10 (“faster in every published domain”)
Native launcher default path that beats Git LFS no-op (~127 ms class) without CPython floor
Commit ≤ best competitor on documented fixture (--no-upload semantics clear)
No-op status/add ≤ Git LFS on same machine profile
Fair whole-checkpoint fetch vs network competitor (drop or split MLflow-local rows)
C++ SHA ≤ Python hashlib (close the ~2× gap if still open)
Published BENCHMARKS.md with pinned machine, clean install, median-of-N, daemon mode labeled
CI perf regression gates that only fail on real regressions (no flake)
C. Agent control plane → 10
100% parity tests: CLI ≡ SDK ≡ plugins (hash, metrics, run linkage, paths)
Typed SDK exceptions matching exit-code registry
Contract matrix: every command × text/json × critical exit codes
Zero human-text leakage ahead of JSON envelopes
Official minimal agent recipe in docs/for-agents.md (copy-paste loop)
Daemon idempotent commit intent (lost response ≠ double commit / confused client)
D. RSI closed loop → 10
Reference open-source improver that runs end-to-end on AV (one repo, one README)
Dual-gate promote enforced in server: metrics + canaries + policy pack
Immutable eval vault + scorer scope separate from trainer tokens
Meta-run lineage UI + API: parent chain, change_sets, improver versions
Freeze/rollback one-command playbook (improver + model + policy)
Budget auto-stop + scheduler hooks with tested failure modes
Strategy/lessons store searchable across runs
Sandbox: tool manifest + action replay for every mutating agent action
E. Reproducibility → 10
Env snapshot as CAS object linked from Run + .avh.replay
av replay execute path (venv/conda target), not only validate/dockerfile
Golden fixtures: bit-identical snapshot IDs across OS
Capture CUDA toolkit, GPU name, critical env, optional conda name
av replay --dockerfile multi-stage, non-root, CUDA base options
F. Registry / server → 10
Webhook DLQ + inspect/replay CLI + disable-after-N
Guaranteed audit coverage of every mutating route + export (CSV/JSONL)
Server-side metrics history + run detail API (lineage, env_snapshot_id, policy outcome)
Partial-fetch and concurrent-push numbers stable in CI against live registry
Documented HA drill green on schedule (not only best-effort)
G. Web UI → 10
Dedicated run detail page (not only expandable row)
Improver lineage + canary status + pending self-edits
Metrics history chart over run commits
Server-side semantic summary (not only client last-two-trees)
Deep-linkable run URLs + polished empty/error states
Optional: hide WebUI in lowmem profile by default (already directionally there)
H. Plugins → 10
Plugins call same functions as SDK — zero CLI/chdir hacks
Parity tests per plugin: Lightning / Transformers / PyTorch / MLflow
Extension guide: new framework only via SDK path
I. Research domains → 10
Each head (aero|physics|math|quant) has: tutorial, golden test, one real dataset example
--record metrics always policy-gateable and documented schema
av inspect feature-complete for claimed formats with failure tests
av sweep + compare produce linkable run graphs in UI/API
Drop or mark experimental any domain verb without tests
J. Enterprise → 10
Entitlements layer (plan/seats/features) separate from RBAC
Hosted path: real Helm + OpenTofu/Terraform reference, not only Compose
SSO/SCIM live IdP test in CI or documented quarterly drill
Support bundle + SLA runbook exercised once
Clear license + commercial boundary on enterprise features
K. Footprint → 10
av doctor --resources recommends profile from free RAM
Auto worker caps at startup from RAM (override with --threads)
Published RSS budgets enforced in optional CI memory gate on all critical paths
Daemon idle-trim proven under multi-hour soak
L. Docs / product packaging → 10
One “15-minute path”: install → commit model → push → agent status JSON
RSI operator guide (human + agent)
Architecture diagram matching actual 1.9 tree (no roadmap lag)
Single version story on PyPI, tags, README (no 1.4 vs 1.9 confusion)
Public status page or badge set: tests, coverage, scorecard, benches
M. Proof / adoption (needed for “10” in the real world)
One external pilot write-up (even small lab)
HOL Guard (or similar) integration merged + mutual README
Show HN / r/MLOps post with one benchmark table and limitations
Video: 3 minutes, cold install to first deduped fine-tune commit
Suggested build order (so 10s land in sequence)

















































PhaseFocusLifts to ~10P1Perf + daemon no-op/commitB, partial CP2Agent parity + idempotency + contract matrixCP3Reference RSI loop + dual gates + freezeDP4Replay execute + snapshot CASEP5WebUI run/improver + webhook/audit depthF, GP6Plugin parity + domain tutorialsH, IP7Enterprise entitlements + IaC referenceJP8Packaging, version clarity, pilot, launchL, MDefinition of “everywhere 10/10”
Every published benchmark domain is a win or explicitly unique
Agent can run a documented loop with only SDK + frozen evals
Human can freeze/rollback without reading source
Coverage/perf/supply-chain gates stay green on master
One outsider reproduces install → first valuable commit in <15 minutes
Short version: finish speed claims, agent parity, one reference RSI loop, real replay, run-centric UI, plugin purity, then enterprise + proof. That is the concrete list; more commands without these will not move the needle to 10.-----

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
