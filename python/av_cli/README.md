# av_cli

Owns the `av` command line interface and every client-side concern: repo init, the
staging index, the local commit DAG, content-addressed storage, remote sync, merges,
signing, diagnostics, and the benchmark tooling. Split so no file is a monolith:
shared logic lives in `core.py`, commands live one-feature-per `cmd_*.py`, and
`main.py` stays a thin compat shell.

- `main.py` - `_AuthRetryGroup` construction, per-module lazy command registration
  (`_LAZY_LOADERS`, V1.5.0 - a command module imports only when one of its names is
  actually resolved; `av --help` order is `list_commands()`'s sort, unaffected), the
  PEP 562 lazy `VaultClient`/`BENCHMARK_NAMES`/`_update_readme_test_badge`, the two
  monkeypatch-target owners (`_find_source_root`, `_update_readme_test_badge`).
- `launcher.py` (V1.5.0) - the real console-script entry point (`av = "av_cli.launcher:main"`
  in `pyproject.toml`); `os`/`sys` only at module scope, decides daemon-vs-in-process
  before importing `click` at all, falls back to `main.py:run`.
- `core.py` - shared multi-consumer helpers: config/root/logging, staging
  (`_compute_stage_result`/`apply_stage_result`/`stage_one_file`,
  avignore/gitignore/default-ignores), restore machinery (`materialize_file`,
  `_materialize_tree`, `_collect_dirty_paths`), pending-push trio,
  `upload_commit_objects` (V1.5.0: optional `only_paths` scoping), `_finalize_commit`,
  THE commit seam `commit_staged()`, thread-count resolution (`resolve_threads`/
  `configure_native_threads`, V1.5.0), env-snapshot identity helpers, JSON envelope +
  exit codes.
- `machine.py`/`cmd_machine.py` (V1.8.0) - `av migrate` (git bundle + untracked files + user home + Claude
  memory, sha256 manifest, FAT32 guard) and `av hardware`; `perfprofile.py` holds the
  `workstation|default|lowmem` defaults (flag > env > config > profile).
- `sci/` (V1.8.0) - shared readers and numeric helpers (formats, arrays, device, units, notebook);
  `cmd_inspect.py`, `cmd_units.py`, `cmd_diff.py --content` sit on top. `refs.py` resolves `REF:path`.
- `sweeps.py`/`runtable.py`/`cards.py`/`repro_state.py` + `cmd_sweep/compare/card/repro.py` (V1.8.0) -
  the experiment workflow; `recording.py` commits a report plus metrics through `commit_scoped_paths`.
- `domains/` + `cmd_aero/physics/math/quant.py` (V1.8.0) - one head command per research domain
  (AGENTS.md grouping rule); every import of numpy/h5py/sympy/pint stays inside function bodies.
- `daemon_protocol.py`/`daemon_common.py`/`daemon_client.py`/`daemon.py`/`cmd_daemon.py`
  (V1.5.0) - the opt-in `av daemon` background command executor (`add`/`status`/`commit`
  only); see `development/architecture.md`'s Daemon Contract for the full design.
- command modules - `cmd_repo.py` (init/update), `cmd_staging.py`
  (config/add/file/unstage/status), `cmd_history.py`
  (commit/branch/checkout/log/stash/list-meta/push), `cmd_sync.py` (clone/pull/merge),
  `cmd_auth.py` (Protected-mode tokens + per-user management),
  `cmd_maintenance.py` (doctor/gc), `cmd_devtools.py` (test/benchmark/badge),
  `cmd_integrations.py` (graph/handoff/webui/plugin imports), `cmd_daemon.py`
  (V1.5.0, `av daemon` start/stop/status/restart).
- agent-facing groups - `cmd_diff.py`, `cmd_context.py`, `cmd_run.py`, `cmd_env.py`
  (snapshot/replay incl. the top-level `av replay` alias), `cmd_policy.py`,
  `cmd_watch.py`, `cmd_registry.py` (export/restore/keygen/attest/verify),
  `cmd_webhooks.py`, `cmd_audit.py`, `cmd_support.py` (redacted diagnostics bundle).
- RSI control plane groups - `cmd_improver.py` (versioned improver artifacts, self-edit
  proposals, the improver promotion gate), `cmd_canary.py` (capability canaries),
  `cmd_eval.py` (task/eval registry, held-out vault, blind scoring), `cmd_budget.py`
  (compute/storage/step quotas), `cmd_freeze.py` (global promote/self-edit kill-switch),
  `cmd_sandbox.py` (sandboxed execution + tool manifests, `cmd_tools.py`),
  `cmd_blackboard.py` (durable shared claims), `cmd_lineage.py` (causal run graphs +
  cross-run search, `av search`), `cmd_strategy.py`/`cmd_lessons.py` (what
  worked/failed, distilled lessons), `cmd_plan.py` (experiment planner objects),
  `cmd_review.py` (reviewer gate + structured objections, `av critique`),
  `cmd_task.py` (curriculum task proposals), `cmd_scheduler.py` (external
  scheduler hooks).
- Enterprise groups - `cmd_tenant.py`/`cmd_user.py`/`cmd_role.py`/`cmd_token.py`
  (DB-backed tenant/user/RBAC/token administration), `cmd_login.py` (SSO device-code
  login, `av login`/`logout`/`whoami`), `cmd_idp.py` (SSO identity provider admin),
  `cmd_scim.py` (SCIM provisioning-token admin), `cmd_admin.py` (`av admin backup`
  create/verify/restore).
- feature modules - `index.py` (`Index`), `merge.py` (pure algorithms), `sync.py`
  (clone/pull primitives), `history.py` (log walking/rendering), `attributes.py`
  (`.avattributes` directives), `client.py` (`VaultClient`), `pointer.py`,
  `fsutil.py`, `handoff.py`, `repl.py`, `docker_runtime.py`, `update_check.py`,
  `speedcheck.py`, `signing.py` (ed25519 commit signatures), `casobj.py` (content-
  addressed CAS objects for non-file RSI artifacts), `actionlog.py` (append-only
  agent action log), `audit_chain_verify.py` (client-side audit-chain verification),
  `session_store.py` (SSO session storage), `enterprise.py` (enterprise/cloud login),
  `graph.py` (the Obsidian vault note generator behind `av graph`), `ui.py` (shared
  terminal rendering helpers), `exceptions.py` (one typed exception per exit code).
- `schemas/` - every published JSON Schema contract (`envelope-1.0`, `event-1.0`,
  `run-1.0`, `webhook-payload-1.0`, `semdiff-1.0`, `avh-2.0`), shipped in the wheel via
  `package_data` so an external validator can check against the exact schema this project
  enforces structurally. Loaded via `core.load_contract_schema()`. See
  [`docs/agents/contracts.md`](../../docs/agents/contracts.md) for the stability policy.

## Design invariants

- **Canonical hashing**: `hash_file_safe` always produces plain SHA-256; layer/chunk
  shards are additional objects, never replacements for content addressing.
- **One restore path**: checkout, clone, pull, and merge all go through
  `_materialize_tree()` - do not add another working-tree writer.
- **One commit writer**: CLI, SDK, watch, and plugins all funnel through
  `commit_staged()` -> `_finalize_commit()`; scoped machine commits ride
  `commit_scoped_paths()`. Never build a second persist path.
- **Offline resilience is sacred**: unreachable/401 pushes queue in
  `.av/pending_push` and drain later; nothing network-fatal ever loses a commit.

## Accounts and plans (v1.11.0)

`accounts_store.py` and `account_api.py` (accounts, PIN, sessions), `cmd_account.py`, `cmd_cloud.py`, `cmd_trial.py`, `cmd_billing.py`,
`cmd_license.py`, `cmd_owner.py`, `cmd_owner_price.py`, `device.py`. `statcache.py` records `status` / `add .` for the native launcher.

## Editions (v1.14.0)

`editions.py` is the only place that says what is AV Lite and what is AV Main: the CLI, daemon, SDK, desktop manifest
and generated docs all read it. `repoformat.py` holds the repository format number and who uses each `.av/` entry,
`journal.py` the one-fsync commit journal and `transport.py` the rule for credentials over plain http.
