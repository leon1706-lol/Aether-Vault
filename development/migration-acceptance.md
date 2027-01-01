# Migration acceptance (v1.16.0)

One row per acceptance criterion. Every proof is a test or a recorded number in this repository. All of it was done with
generated projects, local servers and recorded answers; **no customer's project was migrated, and nothing here claims so.**

| Criterion | Proof | Open or limited |
|---|---|---|
| Data integrity | `tests/migration/test_kill.py`, `test_certificate.py` (a changed byte is found), `test_golden.py`, `test_second_way.py` | — |
| History fidelity | `tests/migration/test_random_histories.py` (every commit, parent and message; Git → AV → Git gives the same tree ids), `test_against_the_tools.py` (what Git LFS and DVC check out), `test_export.py` (Git round trip), `test_worlds.py` | — |
| Semantic fidelity | `tests/migration/test_explain.py`, `test_project.py`, the meaning check in `test_worlds.py` | Run records have one reading interface; the certificate says so |
| Recovery | `tests/migration/test_kill.py` (killed at every state change), `tests/integrations/test_migration_state.py`, `tests/migration/test_bad_network.py` (slow line, cut connections) | The 48-hour run was skipped by the owner (2026-12-29) and has not been done |
| Interoperability | `tests/migration/test_export.py`, `test_export_remote.py`, `test_sync.py`, `tests/integrations/test_bridge_*.py` | — |
| Enterprise governance | `tests/test_migration_org.py`, `test_migration_center.py`, `test_migration_worker.py` | — |
| Security | `threat-model.md` T45–T49, `tests/integrations/test_core_limits.py`, `test_core_http.py`, `test_guard.py`, `test_plugin_process.py` | A plugin's process is not a sandbox against code running as the same user |
| Compliance | `tests/migration/test_privacy.py`, `tests/test_legal_hold.py`, region and retention rules in `test_migration_org.py` | Legal text is a draft, not legal advice |
| Scale | `BENCHMARKS-migration.md` | See there for what was measured |
| Compatibility | `docs/integrations/compatibility.md`, `.github/workflows/integrations-drift.yml`, `tests/integrations/test_adapter_*.py` | Sources tested only with recorded answers are named in `docs/reference/migration-sources.md` |
| Extensibility | `tests/plugin_sdk/`, `examples/plugin-csv-registry/`, `tests/integrations/test_plugin_manager.py` | — |
| Usability | `tests/migration/test_explain.py`, `test_advice.py`, `webui/src/app/__tests__/migrate.test.tsx` | — |
| Reproducibility | `tests/migration/test_engine.py` (same plan, same commits), `python -m av_plugin_sdk.certificate` in `test_certificate.py` | — |
| Operational proof | `tests/migration/worlds.py` and `test_worlds.py` | Generated project worlds only; **not proved with customers** |

## Edition and platform matrix

| Case | Proof |
|---|---|
| Linux and Windows, Python 3.10 and 3.14 | the CI test jobs |
| macOS | CI job `macos-native`: engine, golden, kill and export tests; the install jobs for Lite, Main and Driver |
| AV Lite alone, AV Main; up and down again | `tests/lite/test_migration_editions.py` |
| Driver off (the default) and on | the suites; `tests/integrations/test_core_transfer.py` runs the Driver's download engine |
| Offline | `tests/migration/test_package.py` |
| Interrupted | `tests/migration/test_kill.py` |
| Full disk, bad credentials | `tests/migration/test_engine.py` |
| Damaged source | the adapter tests, `tests/integrations/test_bent_answers.py` |

Import in AV Lite and upgrading to AV Main keep the same repository format; no conversion step exists.

## Built on what was there

Checked on 2026-12-29 by searching the new code for second clients, stores, hash loops and path checks.

| Need | Module that was extended or used |
|---|---|
| Buckets and HTTP sources | `av_integrations/remotes_io.py` (no second S3, Azure or Google client) |
| Sign-ins | `av_engine/accounts_store.py` |
| Outbound addresses | `remotes_io.check_endpoint`, called by `core/http.py`, the only HTTP client of the adapters |
| Paths and names | `av_engine/pathsafe.py` |
| Models, data, notebooks | `sci/formats.py`, `cards.py`, `gguf_header.py`, `sci/notebook.py` |
| Signatures, encryption | `signing.py`, `backup_security.py` |
| File hashes | `core.hash_file_safe`; streams have one loop in `core/transfer.py` |
| Plugin processes | `av_cli/sandbox/` |
| Server side | `org_rules.py`, `alerts.py`, `compliance.py`, leases as in `fabric_routes.py`, `av support-bundle --migration` |

Other `sha256` uses hash a value AV builds itself (a plan, a package entry, a manifest), and `sqlite3` reads the MLflow and
Trackio files read-only besides the migration's own state. Repeating organisation jobs run off the job's lease, not
through `av_server/jobs.py`, which the plan had named.
