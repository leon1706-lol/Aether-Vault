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
- This computer and the installed software - `hardware`, `edition`, `upgrade`, `capabilities`, `quiet`, `device`,
  `storage`, `backend`, `daemon`, `watch`, `doctor`, `ask`, `driver`, `fs`, `docs`, `completion`, `help`, `graph`,
  `webui`, `test`, `benchmark` and `prove` live in `av_areas/system/`; `cmd_machine.py` and `cmd_devtools.py` keep the
  1.16 names.
- Shared readers live in `av_engine/sci/`; the commands of experiment runs and of the research heads live in the
  areas `av_areas/runs/` and `av_areas/research/`; evaluation, canaries, policies, reviews and budgets in
  `av_areas/evaluation/` (each area has a README).
- `daemon.py` (V1.5.0) - the opt-in `av daemon` background command executor (`add`/`status`/`commit`
  only; its protocol and client are in `av_engine`); see `development/architecture.md`'s Daemon Contract for the full design.
- command modules - `cmd_repo.py` (init/update), `cmd_staging.py`
  (config/add/file/unstage/status), `cmd_history.py`
  (commit/branch/checkout/log/stash/list-meta/push), `cmd_sync.py` (clone/pull/merge),
  `cmd_auth.py` (Protected-mode tokens + per-user management),
  `cmd_maintenance.py` (gc).
- agent-facing groups - `cmd_diff.py`, `cmd_run.py`, `cmd_env.py`
  (snapshot/replay incl. the top-level `av replay` alias),
  `cmd_support.py` (redacted diagnostics bundle).
- Governance - `audit`, `compliance`, `hold`, `project`, `trash`, `admin backup`, `secrets`, `registry` and `verify`
  live in `av_areas/governance/`.
- `av migrate`, `av connection`, `av bridge`, `av plugin`, `av webhooks` and `av import-*` live in
  `av_areas/integrations/`; `cmd_integrations.py` keeps the 1.16 name of `graph`, `handoff`, `webui` and the imports.
- RSI control plane - the improver, task, plan, strategy, lessons, blackboard, critique, context, tools, freeze and
  incident commands and `handoff` live in `av_areas/agents/`; `sandbox`, `replay-actions` and `scheduler` in `av_areas/sandbox/`.
- Tenants, users, roles, tokens, sign-in, identity providers and SCIM live in `av_areas/accounts/`.
- feature modules - `repl.py`, `docker_runtime.py` (the terminal of the Docker start-up in the `system` area), `update_check.py`, `enterprise.py` (enterprise/cloud login),
  `ui.py` (shared terminal rendering helpers),
  `driver_frame.py` (what every AV Driver command shares), `frame.py` and `output.py` (running an operation and
  printing its answer).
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
