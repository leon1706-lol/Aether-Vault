# av_cli

The `av` command line interface: the command frame, one `cmd_*.py` per feature, the daemon, the diagnostics and the
benchmark tooling. What happens to a repository is done by [`av_engine`](../av_engine/README.md); this package calls it
and prints. `main.py` stays a thin compat shell.

The old names of the modules that moved (`av_cli.index`, `av_cli.client` and so on) are aliases of the same module
objects, so code written for 1.16 keeps working.

- `main.py` - `_AuthRetryGroup` construction, per-module lazy command registration
  (`_LAZY_LOADERS`, V1.5.0 - a command module imports only when one of its names is
  actually resolved; `av --help` order is `list_commands()`'s sort, unaffected), the
  PEP 562 lazy `VaultClient`/`BENCHMARK_NAMES`/`_update_readme_test_badge`, the two
  monkeypatch-target owners (`_find_source_root`, `_update_readme_test_badge`).
- `launcher.py` (V1.5.0) - the real console-script entry point (`av = "av_cli.launcher:main"`
  in `pyproject.toml`); `os`/`sys` only at module scope, decides daemon-vs-in-process
  before importing `click` at all, falls back to `main.py:run`.
- `core.py` - the command frame: the root group, the JSON envelope, `fail` and the exit codes; it re-exports the
  engine functions that commands and older code read from it.
- `machine.py`/`cmd_machine.py` (V1.8.0) - `av migrate` (git bundle + untracked files + user home + Claude
  memory, sha256 manifest, FAT32 guard) and `av hardware`.
- `sci/` (V1.8.0) - shared readers and numeric helpers (formats, arrays, device, units, notebook);
  `cmd_inspect.py`, `cmd_units.py`, `cmd_diff.py --content` sit on top.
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
- feature modules - `repl.py`, `docker_runtime.py`, `update_check.py`, `speedcheck.py`, `audit_chain_verify.py`
  (client-side audit-chain verification), `enterprise.py` (enterprise/cloud login), `graph.py` (the Obsidian vault note
  generator behind `av graph`) and `ui.py` (shared terminal rendering helpers).
- `schemas/` - every published JSON Schema contract (`envelope-1.0`, `event-1.0`,
  `run-1.0`, `webhook-payload-1.0`, `semdiff-1.0`, `avh-2.0`), shipped in the wheel via
  `package_data` so an external validator can check against the exact schema this project
  enforces structurally. Loaded via `load_contract_schema()`. See
  [`docs/agents/contracts.md`](../../docs/agents/contracts.md) for the stability policy.

## Accounts and plans (v1.11.0)

`account_api.py` (accounts, PIN, sessions), `cmd_account.py`, `cmd_cloud.py`, `cmd_trial.py`, `cmd_billing.py`,
`cmd_license.py`, `cmd_owner.py`, `cmd_owner_price.py`, `device.py`.

## Editions (v1.14.0)

`av_engine/editions.py` is the only place that says what is AV Lite and what is AV Main: the CLI, daemon, SDK, desktop
manifest and generated docs all read it.
