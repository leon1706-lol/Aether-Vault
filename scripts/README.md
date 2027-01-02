# scripts

Owns standalone developer tooling that isn't part of the installed package - things
you run by hand, occasionally, while working on the codebase.

- `run_benchmark_comparison.py` - convenience wrapper running the full cross-tool
  benchmark suite (`benchmarks/`) and writing the Markdown report - what
  `av benchmark --markdown` does, usable without an editable install's console script.
- `check_eager_annotations.py` - AST guard flagging annotations that reference names
  imported later in the file: the py3.10-vs-3.14 eager-annotation trap that once broke
  CI collection while dev machines (PEP 649) never saw it. Resolves the cmd modules'
  `from .core import *` preludes one level deep.
- `build_openssl.sh` - builds the static OpenSSL the Linux wheels link (pinned version and sha256; run by
  cibuildwheel, watched by `security.yml`).
- `e2e_scenario.sh` - the full offline-first live-stack scenario (phases A-N, chaos drills
  incl.) driven against a real `docker compose` stack. See `development/infrastructure.md`
  for what each phase proves and the `AV_E2E_CHAOS=1` gate.
- `append_perf_history.py` - release step (run locally, never in CI - see its own
  docstring): captures a speedcheck entry, appends it to `development/perf-history.json`,
  and re-renders the trend table in `development/BENCHMARKS.md`. Run AFTER
  `av benchmark --markdown development/BENCHMARKS.md`, which fully overwrites that file.
- `new_pc_setup.ps1` (V1.8.0) - checks (`-Check`, default), installs (`-InstallTools`) and sets up the
  project (`-Project`) on a new Windows PC; the other end of `av migrate` (see `docs/getting-started/new-machine.md`).
- `build_docs.py` - generates `docs/reference/*.md`, `docs/testing/formal.md` and the mkdocs nav block (`--check` fails on drift);
  `docs_facts.py` keeps the `<!--fact:NAME-->` values in the docs true (`--write`, `--list`).
- `build_gpu_kernels.py` - rebuilds the AV Driver's GPU kernels (PTX plus checksums) in a container; `--check` is the CI guard.
- `driver_ledger.py` / `driver_complete.py` - the AV Driver phase's ledger (one row per requirement, closed per work package with gate evidence) and the gate that fails while a row is open or Driver code carries an unfinished marker.
- `csi_sanity.py` - the CSI project's `csi-sanity` suite against the CSI driver, with a scratch repository and a stand-in registry (Linux, FUSE).
- `driver_bench_scenarios.py` - benchmark cases that need a remote and a narrow line (some layers, training hint, archive member).
- `driver_bench_compare.py` - fails when a Driver benchmark is clearly worse than the base commit's on the same machine.
- `speed_baseline.py` - times `av`'s start and daily commands, their memory and the server's requests per second; run before and after a restructuring (`development/phase88-speed.json`).
- `move_module.py OLD NEW` - moves a module or package, leaves the old name as an alias of the same module and updates imports, patches and text mentions.
- `lite_limits.py` - builds AV Lite of the last commit and of v1.16.0 and fails when the wheel, its required packages, its commands or its start time leave the limits (CI job `lite-limits`).
- `duplication_check.py` - fails on functions that are the same after renaming.
- `build_registry.py` - writes `python/av_areas/registry.py` from every area's `area.py`; `--check` fails when it is out of date.
- `driver_game_check.py` - records the Driver's memory, graphics memory and quiet mode while a game runs.
- `driver_apps_check.py` - asks Hugging Face, a real Ollama and ComfyUI's source whether `--layout` still reads as they expect.
- `driver_bench_fabric.py` - the cache fabric with 1 to 5 node processes: registry traffic and time, also after a node died.
- `driver_soak.py` - random mounts, reads, edits, commits, damaged objects and killed runtimes, checking every byte. `watchdog_drill.py` - kills or freezes the runtime under load and measures how soon the folder is free, checking that no change is lost.
- `formal_inventory.py` / `check_axioms.py` - the formal inventory (`--draft` proposes entries) and the Lean axiom allow-list check.
- `mutation_check.py` - one AST change at a time over the safety modules; survivors are compared with `development/mutation-baseline.json`.
- `typecheck.py` - `mypy --strict` over the SDK and the pure decision modules.
- `best_practices.py` - the OpenSSF Best Practices answers; `--write` regenerates `.bestpractices.json` and `docs/operations/best-practices.md`, `--check` fails on drift; `set_best_practices_badge.py <id>` puts the badge into the README once the site assigned an id.
- `store_rebuild.py` - whether a wheel rebuilt from a plugin's source holds the same files as the published one (`store-submit.yml`).
- `store_watch.py` - runs a submitted plugin's tests and fails on anything its manifest does not declare (`store-submit.yml`).
- `bench_migration.py` - migration speed, checking share, peak memory and stored bytes, in the shape `bench_gate.py` compares; run by `benchmarks.yml` for base and candidate.
- `integrations_drift.py` - run weekly by `integrations-drift.yml`: names tool releases newer than the lock files test, and public answers that lost a field an adapter reads (`development/integration-shapes.json`).
- `compile_requirements.py` - compiles the hash-locked CI requirement files in `requirements/ci/` with `uv pip compile` (`--check` fails when one is missing or stale after a `pyproject.toml` change, `--upgrade` takes the newest versions).
- `check_advisories.py` - every lock file against osv-scanner; fails from medium severity upwards or on an expired `osv-scanner.toml` entry (`security.yml`).
- `security_status.py` - open Dependabot pull requests, open alerts and failed workflows on master, through `gh`; exit 1 while anything is open.
- `ci_retry.sh` - runs an image download or server start up to three times; never used for tests.
- `apply_repo_settings.py` - dry-run-by-default GitHub settings: the two `master` rulesets, private vulnerability reporting, Dependabot security updates; `--apply` executes (needs admin).
- `backfill_attestations.py` - dry-run-by-default: attaches `aether-vault-<tag>.intoto.jsonl` provenance bundles to existing releases so Scorecard's Signed-Releases check sees them.
- `ci_fresh_registry.sh` - benchmarks: a registry with an empty database, cache and data directory per capture.
- `test_badge.py` / `coverage_badge.py` - write the Shields endpoint JSON for the tests and coverage badges from CI's reports.
- `coverage_lines_gate.py` - fails the CI `coverage` job when the combined report has any uncovered line (AGENTS.md rule 6).
- `clean_checkout_test.ps1` - runs the suite from a copy holding only committable files, in a fresh venv.
- `release_gate.py` - the checks behind `release.yml`'s `gate` job (perf-history has this
  tag, CHANGELOG/VERSIONING are in sync with it, BENCHMARKS.md is current and — on a
  MINOR-or-above release — genuinely fresh, every required CI check is green, `--report
  PATH` renders a Markdown outcome table). Read-only toward PRs; blocks a publish, never
  merges anything.
- `release_smoke.sh` - boots the REAL release compose file
  (`python/av_cli/docker/docker-compose.release.yml`) against a given image ref and
  asserts health/ready/push-pull/protected-mode. One script, several call sites:
  `docker-edge.yml`'s staging smoke, `tests.yml`'s PR preview environment,
  `release.yml`'s rollback drill, and local ad-hoc use.
- `migrations_drill.py` - per-revision upgrade→downgrade→re-upgrade drill
  against a real Postgres, stronger than the one full-round-trip test in
  `tests/test_server.py`.
- `compat_drill.sh` - old-binary-vs-newer-schema rolling-upgrade drill via a
  `git worktree` at a previous release tag; self-calibrates its expected outcome against
  whether that tag actually contains Probleme.md #136's fix, so it never produces a false
  failure regardless of tag history — see its own header before wiring it into any gate.
- `rollback_drill.sh` - deploys the previous release image → this release →
  back to the previous, asserting no data loss across the round trip. Reuses
  `release_smoke.sh`'s compose-override technique but keeps the SAME stack/volumes
  across all three deploys (release_smoke.sh's own cleanup always tears volumes down).
- `check_deprecations.py` - reads `development/deprecations.yml`, reports every
  entry's status, and (`--current-version`) flags anything overdue for removal at this
  repo's own MAJOR-only removal policy (VERSIONING.md).
- `ci_summary.py` - renders a per-job duration-vs-`.github/ci-budgets.yml`-
  budget table for a CI run; `tests.yml`'s `ci-summary` job posts it as a PR comment.
  Never gating — an overrun is a `::warning::` annotation, not a failure.

Anything that graduates into a user- or CI-facing command belongs in
`python/av_cli/` (or `benchmarks/`) instead, so it ships with the package and gets
test coverage. Keep this folder for one-off, checkout-local tooling.

## Editions

`build_docs.py` also writes `docs/reference/editions.md` and the SDK edition table; `bench_gate.py` compares base and
candidate built on the same runner.
