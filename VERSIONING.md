# Versioning, Deprecation & Release Policy

Aether-Vault follows [Semantic Versioning 2.0.0](https://semver.org/): `MAJOR.MINOR.PATCH`.
This page defines exactly what that means for each of the project's compatibility surfaces,
when things may break, and how releases are cut.

## Version history context

- `v0.1.x` were the bootstrap line — pre-1.0, breaking changes were possible between
  minor versions (documented in `development/CHANGELOG.md` each time).
- **`v1.1.1` is the first stable-semver release line**: everything below is a hard promise
  from here on.

## Commit-message numbering (not a version)

A phase lands as one major commit (`V1.8.0: ...`). The fourth segment appears in the
*message* only, on follow-ups after the push, mainly CI fixes (`V1.8.0.1: ci fix ...`,
`V1.8.0.2: ...`), so they can be told apart from the phase itself. Tags, the package version, CHANGELOG headings and the `release.yml` trigger
(`v*.*.*`) stay three-part; the fourth number never reaches a tag or a wheel.

## What each bump means per surface

| Surface | MAJOR (breaking) | MINOR (additive) | PATCH (safe) |
|---|---|---|---|
| **CLI surface** (`av ...`) | Removing/renaming a command or flag; changing a command's output format in a way scripts parse | New commands (`log`, `clone`, `pull`, `merge`), new flags, richer human-readable output | Bug fixes, performance, docs |
| **`.av/` on-disk format** | Changing existing file layouts/index entry semantics so an older binary misreads them | Adding keys readers must tolerate as absent (`layers`, `chunks`) — old binaries stay functional | Fixes to writers only |
| **Registry HTTP API** (`/api/*`) | Removing endpoints/fields clients rely on; changing response shapes incompatibly | New endpoints (`/api/projects`, `/sync/batch-objects`, v1.2.0: `/api/runs*`, `/api/events`, `/api/webhooks*`, `/api/admin/audit`), new optional request params, new response fields (`parents`, `chunks`) — old clients ignore unknown fields | Server-side fixes with identical wire behavior |
| **Config files** (`.av/config`, `.env`) | Removing/renaming keys | New optional keys (`project_id`, `remote_api_token`, `login_mode`, `AV_AUTH_USERS` — v1.1.8's per-user token map is additive; unset keeps Anonymous/single-token behavior byte-identical) | — |
| **Python package** (`import av_cli...`) | Moving/removing public modules/functions | New modules/functions | Internal fixes |

Rule of thumb for reviewers: *if an upgrade would make a previously working script, repo,
or client stop working, it's MAJOR.*

## Deprecation policy

1. **Announce**: deprecations appear in the release's GitHub Release notes AND as a
   `## Phase N` entry in `development/CHANGELOG.md`; where technically possible the CLI
   also prints a visible warning when the deprecated thing is used.
2. **Grace window**: a deprecated CLI surface or API field stays functional for at least
   **one full MINOR cycle** (and never removed inside a PATCH).
3. **Removal** happens only at the next MAJOR boundary, with a migration note.
4. Pre-1.0 exceptions no longer apply: since `v1.1.1` the above is binding on maintainers.

Known standing deprecation candidates (tracked, not yet scheduled): none currently.

### Removed in v1.10.0: one Docker image

Aether-Vault publishes exactly one image, `ghcr.io/leon1706-lol/aether-vault-engine` (`latest`, `vX.Y.Z`, `edge`). The `server-*` and
`webui-*` tags, the Dockerfile's `server`/`webui` targets, the entrypoint's role inference from `DATABASE_URL`/`NEXT_PUBLIC_API_URL`
and `av doctor --compose` are gone, along with the `[docker]` extra that only that flag used; the earlier `aether-vault-server` /
`aether-vault-webui` repository names stopped in v1.3.0.

- **What broke:** pulls of `server-*`/`webui-*` tags, `av doctor --compose` (exit 2, unknown option), and containers that relied on
  an unset `AV_ENGINE_ROLE` to pick `server`/`webui` from their environment.
- **Migration:** use the engine image and set `AV_ENGINE_ROLE=server|webui` explicitly where you scale the halves apart (the HA
  overlay already does); `all` is the default.
- **Why in a MINOR:** the project had no external users of these surfaces when they were removed (owner decision, recorded in
  CHANGELOG v1.10.0).

## v1.2.0 additive surfaces

Runs/events/webhooks/audit endpoints, the JSON envelope + exit-code registry, .avh v2
(reads upgrade v1 documents in memory; writers emit v2), and av_sdk are all ADDITIVE
MINOR features. The one behavioral nuance: commits pushed with an active run now carry a
`run:<id>` tag — consumers matching exact tag sets must tolerate the extra element.

## v1.2.2 additive surfaces

All additive MINOR changes, per surface:
- **HTTP API**: `commits.signature` + `commits.env_snapshot_id` are NEW OPTIONAL response
  fields (older clients ignore them); `/api/admin/audit` gained optional
  `action/since/until/offset` params + `total`; NEW endpoints
  `DELETE /api/admin/audit`, `GET /api/admin/webhook-deliveries`. Commit pushes may now
  carry optional `signature` / `env_snapshot_id` payload keys (unknown-key tolerant).
- **Commit payloads**: optional `signature` and `env_snapshot_id` keys join the hashed
  payload when applicable — commit HASHES change for newly made commits only (they always
  did on any payload evolution); existing history is untouched.
- **CLI**: NEW commands `av audit list` and top-level `av replay`; `av registry keygen`
  upgraded from writing an HMAC secret to generating an ed25519 keypair under `.av/keys/`
  (the old HMAC attest flow still works with a manually configured key);
  `av verify` prefers signatures, falls back to attestation tags, reports UNSIGNED honestly.
- **DB schema**: migration `0003` adds `webhook_deliveries`, `commits.signature`,
  `commits.env_snapshot_id`, `audit_log.status_code` — applied automatically at startup,
  legacy volumes healed zero-touch.
- **Docker**: ONE engine image/container replaces the two-image split; legacy image names
  remain published as aliases of the same image for this cycle ONLY (see deprecation list).

## v1.2.5 additive surfaces

Most of this release is additive MINOR, per surface — but it also contains ONE deliberate
behavior CHANGE, called out first because it is the one a script checking `$?` will notice.

- **Behavior change (fix, not additive) — the exit-code registry is now honored.**
  `AGENTS.md`/`README.md`/`architecture.md` have always published exit codes 10–16 as a
  stable agent contract; four commands never actually raised the documented code. This
  release makes them match the docs:
  - `av commit` with nothing staged: exit **0 → 11** (`nothing_to_commit`).
  - `av merge` with unresolved conflicts: exit **0 → 14** (`merge_conflict`).
  - `not_a_repo` / `auth_failed` paths: exit **1 → 10 / 1 → 12** respectively.
  This is a fix (the documented contract wins over undocumented behavior — it's what
  agents key off), not a new feature — but any script or CI step that branches on the
  literal exit code of these four paths should re-check its assumptions.
- **HTTP API**: `PUT /api/refs/{ref_name}` gains optional `expected_hash` — omitted, it's
  exactly today's last-write-wins; present, a mismatch returns 409 instead of overwriting
  silently (compare-and-swap, additive/opt-in). NEW `GET /api/ready` (readiness, separate
  from the existing DB-free `/api/health` liveness check), `GET /api/runs/{id}/summary`,
  `POST /api/runs/{id}/avh`, `GET /api/admin/audit/export`,
  `POST /api/webhooks/{id}/enable`, `POST /api/admin/webhook-deliveries/{id}/replay`.
  `/api/admin/audit` and `/api/admin/webhook-deliveries` both gain optional filter params
  and an opaque `cursor`/`next_cursor` pagination scheme alongside the existing `offset`
  (offset keeps working; cursor is the recommended path for repeated/agent polling).
  Envelope's `error.data` is a new optional field (structured failure context — conflict
  file lists, racing run ids, etc.) alongside the existing `error.code`/`error.message`.
- **Commit payloads**: unchanged in shape; `env_snapshot_id`-bearing commits made with a
  `snapshot_version: 2` snapshot hash a narrower, machine-independent identity (see below)
  — this is a hashing-INPUT change for NEW snapshots only, not a payload schema change.
- **Env snapshot identity (`snapshot_version: 2`)**: the snapshot document splits into a
  HASHED `env` (python, os_family, pins, seeds, cuda_toolkit_version, a configurable
  critical-env-var set) and an unhashed `observed` context (gpu_names, driver_version,
  hostname, conda_env, interpreter path). `env_snapshot_id` now hashes `{snapshot_version,
  env}` only, enabling identical ids for equivalent environments across machines/OSes.
  **Ids are only comparable within the same `snapshot_version`** — a v1 id and a v2 id for
  the "same" environment will differ; both remain independently resolvable (content-
  addressed lookup is unchanged, so old snapshots never stop working, they just don't
  compare equal to a new capture of the same setup).
- **CLI**: NEW `av audit export`/`prune`; `av webhooks show`/`enable`/`deliveries`/`replay`;
  `av registry keys list`/`fingerprint`/`rotate`, `av registry export-signature`,
  `av verify --signature FILE`; `av policy set --require-signature` (METRIC/OP now
  optional, for a signature-only policy); `av env replay --validate`/`--target-venv`/
  `--conda-env`/`--out`/`--dockerfile --cuda`; `av handoff --publish`. `av pull`/`merge`/
  `clone` gain full `--output json` support (previously human-text only).
- **DB schema**: migration `0004` adds `webhooks.{last_success_at, last_failure_at,
  consecutive_failures, disabled_reason}`, indexes on `audit_log.{username, action}`,
  `runs.avh_object_id` — applied automatically at startup, legacy volumes healed
  zero-touch, same as every prior migration.
- **Docker**: engine-entrypoint.sh restarts a dying subservice independently instead of
  always tearing the whole container down (opt-out via `AV_ENGINE_RESTART_SUBSERVICE=0`);
  graceful drain on stop (`AV_ENGINE_STOP_GRACE_SECS`); legacy image aliases keep
  publishing (see the deprecation-candidates entry above for the updated removal timeline)
  but now log a deprecation warning when their auto-detect path fires.
- **Dataset CDC**: `CHUNKABLE_EXTS` grows from 8 to 15 extensions (additive — a previously
  whole-file-staged format now gets CDC by default; `no-chunk` still opts any glob out).
  New `chunk` `.avattributes` flag force-enables CDC for a glob outside the default set.
  `semdiff`'s `chunks.status` (`"measured"`/`"no_chunks"`) is a new, always-present field
  alongside the existing (still-nullable) `dedup_efficiency`.

## v1.3.1 additive surfaces

**Version-policy exception, recorded rather than silently contradicted:** by this page's
own "What each bump means per surface" table, a release this overwhelmingly additive
(new CLI commands, new HTTP endpoints, new schema fields, zero removed/renamed surfaces)
would be tagged `v1.4.0`. Shipping it as `v1.3.1` is a deliberate owner decision (2026-09),
not an oversight — noted here explicitly so the policy table and the tag don't quietly
disagree with each other. Every individual surface change below still follows the
additive-only rules this page defines; only the VERSION NUMBER chosen for the release as
a whole departs from the table's literal recommendation.

This release adds the RSI (Recursive Self-Improvement) control plane: versioned improver
artifacts, structured self-edit proposals, a dual promotion gate (model vs. improver),
signed/hash-chained policy-as-code, capability canaries, a held-out eval vault, budgets
and auto-stop, a reviewer gate, causal lineage and strategy memory, a pluggable sandbox
executor, and server-side anomaly detection — see `development/architecture.md`'s
per-surface RSI contract sections for the full design reasoning.

- **New exit codes**: `budget_exhausted` (17), `frozen` (18), `review_required` (19),
  `scope_denied` (20) — additive to the existing 10–16 registry. See
  `docs/agents/for-agents.md`'s full table.
- **HTTP API**: ~44 new routes across improvers, change-sets, policy-packs,
  canary-results, freeze, eval suites/results/adapters, tasks, plans, budgets, scheduler,
  causal-links, strategy, lessons, reviews, critiques, blackboard, cross-run search,
  sandbox-jobs, tool-manifests, and action-logs — all new paths, no existing endpoint's
  shape changed. Scoped-token authorization (`require_scope()`) is additive to
  `AV_AUTH_USERS`: a bare-string or legacy-dict entry, and `AV_API_TOKEN`, all resolve to
  `["*"]` (unrestricted) — zero behavior change for every deployment that predates scopes.
- **New event kinds**: `improver`, `change_set`, `policy`, `canary`, `freeze`, `eval`,
  `review`, `blackboard`, `sandbox`, `anomaly` — additive to the existing `commit` · `ref`
  · `run` · `gc` · `webhook_test` set, same `GET /api/events?kinds=` filter.
- **New schema files**: `improver-1.0`, `change-set-1.0`, `policy-pack-1.0`,
  `eval-suite-1.0`, `tool-manifest-1.0`, `action-log-1.0` — see `docs/agents/contracts.md`.
  Additive optional fields on existing schemas: `run-1.0` gains `kind`, `improver_id`,
  `integrity_signals`, `plan_id`, `budget_id`, `stop_reason` (all absent/null-tolerant on
  older rows); `avh-2.0`'s `lineage` gains `improver_id`.
- **CLI**: ~20 new command groups (`improver`, `canary`, `freeze`, `incident`, `eval`,
  `task`, `plan`, `budget`, `scheduler`, `review`, `critique`, `lineage`, `search`,
  `strategy`, `lessons`, `blackboard`, `sandbox`, `replay-actions`, `tools`) plus new
  subcommands/flags on `av run` (`--kind`, `--improver-id`, `stop`, `branch-policy`,
  `auto-stop-check`, `integrity-check`) and `av policy pack` (`publish`/`show`/`log`/
  `verify`). `av verify` registered as a top-level alias (was documented, never wired —
  a pre-existing gap, not a new feature, see Probleme.md).
- **Python SDK**: `av_sdk.Repo` gains one method per write-capable RSI surface (see
  `development/architecture.md`'s "RSI SDK Surface Contract"), each raising the matching
  typed `SDKError` subclass (`BudgetExhaustedError`, `FrozenError`,
  `ReviewRequiredError`, `ScopeDeniedError`) — additive to the existing exception set.
- **DB schema**: migrations `0006`–`0010` add `runs.{kind, improver_id,
  integrity_signals, plan_id, budget_id, stop_reason, lessons_id}` and 17 new tables
  (`improver_versions`, `change_sets`, `policy_packs`, `canary_results`,
  `project_freeze`, `eval_suites`, `eval_results`, `eval_adapters`, `tasks`, `plans`,
  `budgets`, `causal_links`, `strategy_entries`, `lessons`, `reviews`, `critiques`,
  `blackboard_entries`, `sandbox_jobs`, `tool_manifests`, `action_logs`) — applied
  automatically at startup, legacy volumes healed zero-touch, same as every prior
  migration; each has a real, tested `downgrade()`.
- **Config files**: two new local, additive-only files — `.av/improver_policy.json`
  (the improver-gate sibling of `.av/policies.json`, deliberately its own file so the
  pinned model-gate contract stays untouched) and `.av/tool_manifests/<improver_id>.json`
  (per-improver-version sandbox permissions, fails closed when absent).

## v1.3.2 additive surfaces (see development/CHANGELOG.md Phase 60)

E0/E1/E4 core, E5 (HA), E6 (DR), E7 (security scanning), and E8 (support tooling)
shipped under this version. E2 (SSO) and E3 (SCIM) did NOT ship under v1.3.2 — tracked
separately (see the v1.3.3 section below and `todo.md`). Every surface below follows the
same additive-only rules this page defines — nothing here changes existing behavior for
a deployment that sets none of the new env vars.

- **HTTP API**: ~15 new routes across identity/tenancy — `/api/tokens*`, `/api/tenants*`,
  `/api/users*`, `/api/roles`, `/api/role-bindings*`. All new paths, no existing
  endpoint's shape changed. Six previously-unscoped admin routes (`/api/admin/gc`,
  `/api/admin/audit*`, `/api/admin/webhook-deliveries*`) now require the `admin` scope —
  a documented **fix**, not additive: a token with an EXPLICIT scope list that does not
  include `admin` (never the common unrestricted default) loses access to these six
  routes specifically. Flagged here per this page's own rule of thumb ("if an upgrade
  would make a previously working script stop working, it's MAJOR") — accepted as a
  deliberate, narrow exception because the prior state was a genuine, undocumented
  security gap (any authenticated token, however narrowly scoped, could trigger GC or
  read/prune the audit trail), the same class of judgment call v1.2.5's exit-code fix
  made for a pre-existing contract violation.
- **New exit code**: `tenant_denied` (22), additive to the 10–20 registry. Exit code 21
  (`login_required`) is reserved but deliberately NOT yet registered anywhere (no real
  caller exists until `av login`/SSO sessions ship).
- **CLI**: 4 new command groups — `av token create/list/revoke`, `av tenant create/show`,
  `av user create/list/suspend`, `av role list/grant/bindings/revoke`. `av auth *` is
  completely unchanged and remains the documented `.env`-based path; these are the
  DB-backed, remote-administrable alternative alongside it, not a replacement.
- **DB schema**: migrations `0011`–`0014`. `0011` adds eleven new tables (tenants,
  projects, users, user_identities, groups, group_members, roles, role_bindings,
  api_tokens, sso_providers, sessions), seeding a default tenant and six built-in roles.
  `0012`/`0013` add `tenant_id` to 28 pre-existing tables (nullable+backfilled, then NOT
  NULL+FK+row-level-security) — every pre-existing row backfills to the same seeded
  default tenant, so an unconfigured deployment's data is untouched in substance. `0014`
  widens `objects`/`trees`' primary keys to include `tenant_id` — a schema prerequisite
  only; no runtime behavior change ships with it. Each has a real, tested `downgrade()`.
- **Config/env vars**: `AV_TENANCY_ENFORCE` (default off — row-level security and the
  application-layer tenancy guard are both fully inert until set), `AV_RATE_LIMIT_BACKEND`
  and `AV_AUTH_SPIKE_BACKEND` (default `memory` — opt into a Redis-backed counter for
  correctness under multiple server replicas; both fail open on a Redis error),
  `AV_AUTH_CACHE_TTL_SECS` (default 30 — the DB-backed-token resolution cache window).
- **Python SDK**: `av_sdk.exceptions.TenantDeniedError`, additive to the existing
  exception set.
- **The RLS-superuser gap is fixed** (migration `0015`) — a new non-superuser `av_app`
  Postgres role, granted exactly SELECT/INSERT/UPDATE/DELETE. `AV_APP_DATABASE_URL`
  (optional, additive) routes ordinary request-serving sessions through it instead of
  the superuser role migrations still use; `docker-compose.yml` sets this by default,
  closing the gap in this repo's own reference topology specifically. Live-verified: a
  raw SQL probe connected as `av_app` with only `app.tenant_id` set sees exactly one
  tenant's rows, with no application code involved at all.

## v1.3.3 additive surfaces

Closes every enterprise-readiness gap deliberately deferred out of v1.3.2 as "too large
for one pass": audit-log hash-chaining/signing, `/api/metrics`, per-tenant CAS storage
isolation, SSO (OIDC + SAML 2.0), and SCIM 2.0 provisioning. Every surface below is
additive and off-by-default (an SSO/SCIM route simply has nothing configured to act on
until an admin runs `av idp add`/mints a `scim` token; `pysaml2` absent just means the
SAML routes aren't mounted, not a startup failure).

- **HTTP API**: `GET /api/admin/audit/verify` (± `since_id`), `GET
  /api/admin/audit/public-key`, `GET /api/metrics`, `GET /api/auth/whoami`. SSO:
  `/api/sso-providers*` (CRUD), `/api/auth/oidc/{id}/login|callback`,
  `/api/auth/device/code|verify|token`, `/api/auth/saml/{id}/metadata|acs|sls`. SCIM:
  the full `/scim/v2/*` surface (RFC 7643/7644). All `admin`-scoped (SSO/SCIM CRUD) or
  gated by a dedicated `scim`-scoped token (the SCIM data routes themselves) — never
  reachable by a token that predates this release without an operator deliberately
  minting a new one.
- **DB schema**: migration `0016` adds `audit_log.chain_hash` (NOT NULL, backfilled for
  every pre-existing row) and `audit_log.signature` (nullable). No new migration for
  SSO/SCIM — every table they need (`sso_providers`, `user_identities`, `groups`,
  `group_members`, `sessions`) already exists from migration `0011`. A real, tested
  `downgrade()` for `0016`.
- **Config/env vars**: `AV_AUDIT_SIGNING_KEY_PATH` (default unset — chain-hashing works
  regardless; signing is additionally on once set), `AV_CAS_ISOLATION` (default
  `shared`), `AV_SECRET_KEY` (already existed for commit signing; now also required to
  create an SSO provider with a client secret, or to issue OIDC state cookies — refused
  with a clear error when unset, never stored/sent in plaintext), `AV_SESSION_TTL_SECS`
  (default 8h), `AV_DEVICE_CODE_TTL_SECS` (default 600), `AV_PUBLIC_URL`/`AV_WEBUI_URL`
  (already existed; now also used to build OIDC/SAML redirect URIs).
- **CLI**: `av audit verify` (± `--since-id`, `--export`/`--public-key`), `av
  login`/`logout`/`whoami`, `av idp add|list|show|test|remove`, `av scim
  status`/`token create|revoke`. `av init --mode enterprise` now genuinely logs in (was a
  stub through v1.3.2) — zero call-site changes needed in `cmd_repo.py`, since
  `enterprise.py`'s `EnterpriseAuthProvider` Protocol never changed.
- **Exit codes**: `login_required` (21) is now a real, produced code (`av login`'s
  device-code flow timing out) — it sat reserved-but-unregistered since v1.3.2
  specifically until a real caller existed; see `docs/agents/for-agents.md`.
- **Behavior note, not a contract break**: `_audit_row_dict`'s JSON shape (list/export
  routes) gained two new keys (`chain_hash`, `signature`) — additive per this page's own
  rule (existing keys unchanged, consumers that read specific fields are unaffected; a
  consumer doing an exact-key-set comparison would need updating, but no such consumer
  exists in this codebase's own test suite, checked directly rather than assumed).
- **A real fix, not new surface**: `identity.py::_permissions_for_subject` now actually
  expands a user's effective permissions through their group memberships — `role_bindings`'
  own docstring always promised this, but it was silently inert for a `subject_type ==
  "user"` principal before this release. SSO's group→role mapping and SCIM's group sync
  both depend on this; it was untested before this release closed the gap.
- **Known, disclosed limitation**: SSO is verified end-to-end against a genuinely
  standards-conformant IdP is the intended verification path, but this release ships
  without a live Keycloak compose overlay — the protocol code (PKCE, ID-token/JWKS
  validation, SAML assertion signature/conditions via `pysaml2`, replay protection) is
  real and unit/integration-tested against this server's own routes, but has not yet been
  driven end-to-end against a real external IdP in this environment. Treat OIDC/SAML as
  implemented-and-locally-tested, not yet field-verified against Okta/Entra/Keycloak.

## v1.3.4 additive surfaces

Not a product-surface release (no new HTTP routes/DB schema/CLI commands) — this closes
`todo.md`'s 40-item CI/CD backlog. Additive in the sense that matters for this table: no
user-facing contract changed, only the pipeline that guards them and, incidentally, one
real product-code fix (below) that closes a genuine schema-compatibility gap.

- **New CI surfaces**: `codeql.yml` (SAST); `gitleaks`, `test-linux`, `contract-matrix`,
  `migrations-drill`, `lint-workflows`, `preview-env`, `ci-summary`
  (`tests.yml`); `macos-install-smoke`, `dr-drill`, `compat-drill`, `deprecation-dry-run`
  (`nightly.yml`); `verify-install`, `rollback-drill` (`release.yml`); `staging-smoke`
  (`docker-edge.yml`). Full list: `development/infrastructure.md`'s CI Job Map.
- **New scripts**: `release_smoke.sh`, `migrations_drill.py`, `compat_drill.sh`,
  `rollback_drill.sh`, `check_deprecations.py`, `ci_summary.py`.
- **New config files**: `.github/CODEOWNERS`, `.github/ci-budgets.yml`,
  `.github/required-checks.txt`, `.gitleaks.toml`, `development/deprecations.yml`.
- **Image changes**: the engine/server/webui images now carry a real
  `org.opencontainers.image.version` (previously always `0.0.0.dev0`, Probleme.md #69),
  a `HEALTHCHECK`, and (release path only) linux/arm64 alongside linux/amd64. SSO/SAML
  extras (`authlib`, `pyjwt`, `pysaml2` + native `xmlsec1`/`libxml2`) are now actually
  installed in every image — previously dead code in every shipped container despite
  `pyproject.toml`'s own comment claiming otherwise.
- **A real fix, not new surface**: `database.py::_ensure_schema_sync()` no longer
  crashes when an older server binary boots against a database a newer replica has
  already migrated past what the older binary's own alembic chain recognizes — see
  Probleme.md #136. Additive/backward-compatible per this page's own schema-compatibility
  rule above; no behavior change for the common case (a binary booting against a schema
  it DOES recognize).
- **Known, disclosed limitation**: this release's Docker/release-pipeline changes
  (multi-arch build, the new drill scripts, the Dockerfile's SSO/SAML native-build
  changes) were authored and reasoned through without a reachable Docker daemon in the
  session that wrote them — real, but not yet locally end-to-end verified; their first
  genuine proof is the next CI run against them, or a local run once Docker Desktop is
  available. `scripts/compat_drill.sh` and `rollback_drill.sh` additionally cannot fully
  prove themselves until a tag past this release's own fixes exists to drill against —
  see each script's own header for exactly what that means.

## v1.3.6 additive surfaces (see development/CHANGELOG.md Phases 64-65)

Not a product-surface release (no new HTTP routes/DB schema/CLI commands) — this is the
first real tag cut since v1.2.4, so it carries everything accumulated in CHANGELOG.md
since then, most recently: closing v1.3.4's own CI gaps and a repo-wide comment-condensing
pass (Phase 64/V1.3.5), and a CDC-chunking correctness fix (Phase 65/V1.3.6,
Probleme.md #140) where `chunk_and_hash_file`'s `max_chunk` cap could silently become a
soft cap near EOF. Existing contracts (JSON envelopes, exit codes, `.avh`, HTTP payloads)
are unchanged; the fix only changes chunk boundaries a `.pt`/`.pth`/etc. artifact above
the LFS threshold is split into on disk, which is an internal storage/dedup detail, not a
user-facing contract.

## v1.4.0 additive surfaces (see development/CHANGELOG.md Phase 67)

Vanilla PyTorch join Lightning/Transformers/MLflow as a first-class `av_plugins`
framework: unlike those, plain PyTorch has no callback system to hook, so instead of a
framework-injected callback the plugin is an explicit object the training loop calls.
Every surface below is additive and off-by-default (nothing changes for an install that
never adds the `[pytorch]` extra or calls `av import-pytorch`).

- **Python package**: `av_plugins.pytorch` — `AetherVaultCheckpointer` (`start()`/`save()`/
  `finish()`, also a context manager), plus module-level `load_checkpoint()`,
  `latest_checkpoint()`, and `import_checkpoint()`. Built on the same seam as every other
  plugin (`_shared.commit_scoped()`/`push_pending()` → `core.commit_scoped_paths()`/
  `core.flush_pending_push()` directly — no chdir, no CLI hop).
- **CLI**: `av import-pytorch <checkpoint_path> [--tag TAG]` — backfills a pre-existing
  checkpoint not captured live by the checkpointer, mirroring `import-lightning`/
  `import-transformers`/`import-mlflow`.
- **Packaging**: new optional extra `pytorch = ["torch>=2.0"]` in
  `[project.optional-dependencies]`.
- **On-disk artifact contract**: `AetherVaultCheckpointer.save()` writes a `torch.save`
  payload tagged `{"av_format": 1, ...}` — `model`/`optimizer`/`scheduler` state dicts
  (each omitted, not null, when not passed), `epoch`/`step`/`metrics` when given. This is
  a new, versioned artifact shape (bump `av_format` on any future incompatible change),
  not a change to any existing JSON envelope/exit-code/`.avh` contract.
- **Tags**: commits from the checkpointer carry the caller's own `tag` (if any, matching
  the other plugins); backfills via `import_checkpoint()`/`av import-pytorch` add
  `pytorch-import`, matching `lightning-import`/`transformers-import`/`mlflow-import`.
- **`torch.load` behavior note, not a contract break**: `load_checkpoint()` tries
  `weights_only=True` first (torch >= 2.6's own safe default) and falls back to
  `weights_only=False` only if that rejects the file — relevant if a caller's `extra=`
  payload holds arbitrary picklables.

## v1.5.0 additive surfaces (see development/CHANGELOG.md Phase 68)

A performance release. Two surface-level changes cross the MINOR threshold; everything
else (import-graph lazy loading, C++ GIL release, SHA-256 bulk update, deterministic
threaded `add`, commit-path scoping) is an internal speed change with no altered
contract.

- **New CLI command group**: `av daemon start/stop/status/restart` — an opt-in,
  off-by-default warm background process serving `add`/`status`/`commit` faster. Calls
  the exact same click command objects as the in-process path, so it changes latency
  only, never a command's output/exit-code/JSON-envelope contract. Disabled by default;
  `AV_NO_DAEMON=1` always wins regardless of any opt-in.
- **Default-behavior change**: `av add`/`av status` now skip a built-in list of directory
  names (`venv`, `.venv`, `node_modules`, `build`, `dist`, `.tox`, `.mypy_cache`,
  `.pytest_cache`, `.eggs`, `site-packages`, ...) and honor a project's `.gitignore` (root
  patterns only — no `**`, negation and anchoring supported) when present, in addition to
  the existing `.avignore`. `AV_NO_DEFAULT_IGNORES=1` restores the old walk-everything
  behavior exactly. A file explicitly `av add`-ed inside an otherwise-ignored directory
  stays tracked (ignore rules only affect the implicit walk, never an explicit path).
- **Threading, on by default**: `av add`'s file-hashing/staging work is now parallelized
  (`--threads`/`AV_THREADS`/`.av/config`'s `"threads"` key, auto-sized to the CPU count by
  default). Output is guaranteed byte-identical to the old single-threaded path regardless
  of thread count — `.av/index`, the object set, and the tree hash are all proven
  deterministic across `AV_THREADS` ∈ {1,2,4,8}. `AV_THREADS=1` takes the literal old
  code path, not a one-worker pool, as an explicit escape hatch.
- **Not a contract change**: `.av/index`/`pending_push` dropped `indent=2` (still valid
  JSON, just not pretty-printed — nothing reads these files by hand); this is purely a
  storage-format compaction of files nothing outside `av` itself parses.

## v1.6.0 additive surfaces (see development/CHANGELOG.md Phase 69)

A performance-closure release, MINOR because of one default-behavior change and several
new surfaces; every other change (fused staging, hardware-dispatched SHA-256, server-side
caching/batching) is an internal speed change with no altered contract.

- **Default-behavior change, called out first**: the daemon (`av daemon`, opt-in since
  v1.5.0) now **auto-spawns by default** — a first `av add`/`status`/`commit`/... in a repo
  warms a background daemon for later invocations automatically, rather than requiring
  `av daemon start` or an opt-in env var. `AV_NO_DAEMON=1` is the unconditional escape
  hatch; `AV_DAEMON=0` or `.av/config`'s `"daemon":{"enabled":false}` are scoped opt-outs
  that still let an already-running daemon serve requests. Output is guaranteed
  byte-identical to the in-process path regardless of which one actually ran (same
  underlying click command objects) — this changes latency and process lifetime only.
- **Daemon allowlist grew**: from v1.5.0's `{add, status, commit}` to
  `{add, status, commit, push, fetch, unstage, log, diff, context, run}` — every module
  backing an allowlisted command is statically verified to never prompt.
- **New CLI command**: `av fetch [PATH...] [--layer NAME]... [--all]` (+ `Repo.fetch()` in
  the SDK) — downloads the objects a tracked path needs at HEAD into `.av/objects` without
  touching the working tree, including fetching a single named layer of a layer-split
  checkpoint.
- **New native `av` launcher** (Windows and POSIX, the latter written to the same protocol
  but CI-verified rather than locally-verified on this project's Windows-only dev box): a
  small compiled executable that speaks the daemon's wire protocol directly for an
  allowlisted command against a warm daemon, with zero Python startup cost, falling back
  transparently to the real Python CLI (`av-py`, `python -m av_cli.launcher`, or
  `AV_PYTHON`) for anything it can't handle. `av` itself IS this binary now on a successful
  build — `av-py` remains the permanent, guaranteed, always-present pure-Python entry
  point regardless of platform or build outcome.
- **New/changed env vars** (all additive, all optional): `AV_SHA256_BACKEND`
  (`auto`/`scalar`/`sha-ni`/`arm-sha2`) forces a hashing backend; `AV_STAGE_FUSED` (default
  on) and `AV_STAGE_BUFFER_MB` (default 32) control the fused single-read staging paths for
  CDC-chunked and safetensors artifacts; `AV_HTTP_TIMEOUT` overrides the client's read
  timeout; `AV_PYTHON` names an explicit interpreter for the native launcher's fallback;
  `AV_NO_UPDATE_CHECK` skips the PyPI version probe; `AV_UVICORN_WORKERS`,
  `AV_DB_POOL_SIZE`, `AV_DB_MAX_OVERFLOW` size the server process.
- **New C++ bindings** (`aether_core`): `hash_backend()`/`set_hash_backend()`,
  `release_pool()`, `stage_cdc()`, `stage_safetensors()` — all additive; every existing
  binding (`hash_file`, `split_and_hash_safetensors`, `chunk_and_hash_file`, ...) keeps its
  exact prior signature and output.
- **GC response gained an additive field**: `bloom_rebuilt: bool` — whether the sweep
  actually triggered a Bloom Filter rebuild (skipped when nothing was deleted, since an
  unchanged alive set is already correctly represented incrementally).
- **`/api/objects/{hash}` gained real `Range`/`ETag`/caching support** — a client that
  already handled 200 responses is unaffected; one that wants resumable/partial downloads
  can now use standard HTTP `Range` requests.
- **Not a contract change**: split-artifact restore (`checkout`/`stash`/`clone`/`pull`/
  `merge`) no longer also writes the reassembled whole-file blob into `.av/objects` for a
  layer-split or CDC-chunked entry — this only affects local disk usage after a restore,
  never the working-tree content or the index/tree format.

## v1.6.1 additive surfaces (see development/CHANGELOG.md Phase 70)

A closure release for v1.6.0's own flagged gaps plus CI hardening — PATCH: no behavior
change any existing caller would observe (every addition below is either internal or a
purely additive status/JSON field).

- **`av daemon status` gained additive fields**: `rss_mb`, `uptime_s`, `requests_served`,
  `trimmed` — a client reading `pid`/`cli_version`/`protocol`/`repo_root`/`endpoint` only is
  unaffected. The status file is now refreshed after every served request and every idle
  trim, not written once at startup only.
- **New env var**: `AV_DAEMON_TRIM_SECS` (default 30) — idle-trim threshold for the
  daemon's memory-release watchdog (`release_pool()`/`gc.collect()`/`malloc_trim`).
- **New env var (build-time only)**: `AV_REQUIRE_LAUNCHER` — makes a native-launcher
  compile failure a hard build error instead of a silent shim fallback; set in
  `release.yml`/`launcher-native-posix` CI only, never relevant to an installed package.
- **New internal parameter, not user-facing**: `fsutil.atomic_write_text/json(...,
  durable=False)` and `sync.write_fetched_commit(..., durable=True)` — `av clone`'s own
  commit-file writes opt into the non-durable fast path; every other caller (including `av
  pull`/`av merge`) keeps the durable default unchanged. No CLI/SDK/HTTP surface exposes
  this — a clone's on-disk result is identical either way, just written faster.
- **Not a contract change**: the commit hash/signature computation was refactored to reuse
  one shared canonicalization function instead of two independently-maintained ones —
  verified byte-identical output (`tests/test_signing.py`), so no existing commit hash or
  signature is affected.

## v1.6.3 additive surfaces (see development/CHANGELOG.md Phase 71)

The footprint / RAM phase. Everything below is additive — a caller that ignores every new
flag, field, parameter and env var observes identical behavior, with one deliberate
exception called out last (a request that was already outside the documented contract).

- **CLI flags**: `av doctor --resources`; `av benchmark --lowmem` / `--min-free-mb N`
  (plus a hidden internal `--dump-results PATH` the `--lowmem` parent uses on its own
  children); `av test --lowmem` / `--min-free-mb N`.
- **JSON envelope keys**: `doctor.resources` (object, `null` without the flag);
  `daemon status.peak_rss_mb`; `test.lowmem` (per-file counts and peak RSS).
- **HTTP**: `limit`/`offset` on every formerly unpaged list endpoint (`/api/eval/adapters`,
  `/api/tasks`, `/api/plans`, `/api/budgets`, `/api/causal-links`, `/api/reviews`,
  `/api/critiques`, `/api/blackboard`, `/api/action-logs`, `/api/webhooks`, `/api/tokens`,
  `/api/users`, `/api/role-bindings`; default 500, max 2000, response shapes unchanged) and
  on `/api/refs` (default 1000, max 5000, ordered by name; the flat `{name: hash}` shape
  is unchanged, and `VaultClient.list_refs`/`av registry export` walk `offset` so callers
  still receive the complete mapping). `POST /api/objects/{hash}` may return `413` when the
  operator sets `AV_MAX_UPLOAD_BYTES` (default 0 = unlimited, i.e. off). `GET /api/metrics`
  gained `av_process_rss_bytes` and `av_process_peak_rss_bytes`.
- **Validation tightened on already-invalid input (the one visible change)**: every `limit`
  query parameter now carries a maximum (`/api/commits` 500, `/api/runs` 1000, `/api/refs`
  and `/api/sync/refs` 5000, the RSI lists 500, `/api/events?wait` 60 s) and returns `422`
  above it. Previously such a value was honored and returned the whole table; no shipped
  client (CLI, SDK, WebUI, export) ever sent one — `registry export` used 200/1000, `sync`
  500, the dashboard ≤ 100 — so this is a contract *statement*, not a break.
- **New env vars** (each documented in `development/infrastructure.md`): CLI —
  `AV_STAGE_WORKERS_MAX`, `AV_STAGE_RESERVE_MB`, `AV_MEMORY_GATE`,
  `AV_MEMORY_BUDGET_MULTIPLIER`, internal `AV_DAEMON_SERVING`; server —
  `AV_MAX_UPLOAD_BYTES`, `AV_AUTH_CACHE_MAX_ENTRIES`, `AV_AUTH_SPIKE_MAX_KEYS`,
  `AV_UVICORN_LIMIT_CONCURRENCY`, `AV_WEBUI_NODE_HEAP_MB`; compose interpolation —
  `AV_ENGINE_ROLE` (default `all`, previously hard-coded), `AV_ENGINE_MEM_LIMIT`,
  `AV_DB_MEM_LIMIT`, `AV_REDIS_MEM_LIMIT`, `AV_PG_SHARED_BUFFERS`, `AV_PG_WORK_MEM`,
  `AV_PG_MAINT_WORK_MEM`, `AV_PG_EFFECTIVE_CACHE`, `AV_PG_MAX_CONNECTIONS`,
  `AV_REDIS_MAXMEMORY`, `AV_HEALTHCHECK_INTERVAL`.
- **Compose/image**: every service now has a `deploy.resources.limits.memory` cap, Postgres
  runs with explicit `-c` memory settings, Redis with `--maxmemory … volatile-lru`, and the
  engine healthcheck is `/engine-healthcheck.sh` (baked into all three image targets;
  interval 30 s). A container started from a pre-V1.6.3 image with the new compose file
  reports `unhealthy` (the script isn't in the old image) while serving normally — rebuild
  or pull the image. `av doctor --compose` now writes `AV_ENGINE_ROLE=${AV_ENGINE_ROLE:-all}`
  and an engine memory limit into the migrated file.
- **Helm values**: `engine.uvicornWorkers`, `engine.limitConcurrency`, `engine.nodeHeapMb`,
  `engine.maxUploadBytes`, `resourcesByRole.{all,server,webui}`; top-level `resources` is now
  `{}` by default and, when non-empty, overrides the per-role preset (a chart user who set
  `resources` explicitly sees no change).
- **File schemas**: `rss-scoreboard-1.0` (`scripts/rss_scoreboard.py`), `perf-history-1.1`
  (adds a per-entry `rss_mb` map; 1.0 files are read unchanged and rewritten as 1.1),
  `benchmark-results-1.0` (internal to `av benchmark --lowmem`). `av benchmark --save-json`
  snapshots gain a `_rss_mb` key that `--baseline` comparison ignores.
- **Internal, not user-facing**: `fsutil.atomic_write_chunks`, `Index.iter_serialized/
  serialize` (the on-disk index is byte-identical), `sync.iter_project_commits`,
  `history.load_commit_meta`, `core.effective_stage_workers/stage_worker_budget_mb/
  release_native_pool`, `av_engine.sysres`, `av_areas.system.service.lowmem`, `av_areas.system.service.resources`,
  `av_server.gc_mark`, `av_server.sysres`, `benchmarks.tool_runner.time_subprocess(rss_key=)`
  and `Row.rss_mb`, `redis_cache.add_hashes` accepting any iterable.
- **Not a contract change, but a fix**: `av watch` now re-commits a modified, already-tracked
  file (it never did — see Probleme.md); `av clone` of a chunked artifact no longer prints a
  progress line inside the `--output json` envelope; the HA nginx LB accepts uploads
  larger than 1 MiB; the README benchmark-ratio sync only rewrites its own rows.

## Database schema compatibility

The schema is owned by Alembic (`python/av_server/migrations/`). Server startup upgrades
to head automatically; databases created before the Alembic adoption are detected and
healed + stamped zero-touch on first boot with a v1.1.x-or-newer server image. New schema
changes append reviewed migrations — never edit an applied one. Operators running
persistent registries should still read the changelog before upgrading: new columns are
always additive and nullable/default-safe.

## Transport defaults (behavior note)

Since the v1.1.x hardening cycle, the server's CORS allow-list defaults to the webui
origin (`http://localhost:3000`) instead of `*`, and `POST /api/admin/gc` is rate-limited
to 10/minute by default. Both pre-1.1.x behaviors remain available explicitly via
`AV_CORS_ORIGINS="*"` and `AV_RATE_LIMIT_GC=off` for deployments that want them.

## v1.7.0 additive surfaces (see development/CHANGELOG.md Phase 76)

The first tag since v1.4.1, so it also carries everything from the v1.5.0-v1.6.3 sections above, which were never tagged.

- **New commands:** `av restore --source <hash> PATH...` and `av rm [--cached] PATH...`.
- **New `.av` state, additive:** `.av/lock` and `.av/queue.lock`; `.av/index` gains a `removed` list only while a deletion is staged, and an index without one keeps its exact bytes. An older binary reads both.
- **New `error.data.reason` values on exit 15:** `corrupt_state`, `repo_locked`, `bad_metric`, `missing_object`, `path_outside_repo`. No new exit code.
- **`av status --output json` and `Repo.status()` gain `removed`.** `av promote --output json` on a denial now says `ok:false` with `error.code: "policy_denied"`, as `docs/agents/for-agents.md` always promised, and `data` keeps its fields.
- **Behaviour that was a bug and now fails loudly:** a corrupt index or queue stops the command; `restore` and `checkout` exit 15 on a missing or corrupt object; `checkout` refuses to overwrite an untracked file unless `--force`; `--metric` refuses a malformed entry or a non-finite number; `av log --branch missing` exits 15 in text mode.

## How a release happens

1. Merge work to `master`; CI (all `tests.yml` jobs — see `development/infrastructure.md`'s CI Job Map for the current list) must be green.
2. Curate the release notes: the newest `CHANGELOG.md` entry reads `## vX.Y.Z — YYYY-MM-DD · Phase N`
   with a one-line summary and `### Added/Changed/Fixed` sections, written once
   `Aether-vault-Obsidian-Vault/Essential-Tasks.md` has actually been run end to end for this
   release — the `gate` job below checks that shape.
3. Re-capture perf numbers, IN THIS ORDER (the first step fully
   overwrites `BENCHMARKS.md`, so the second must come after it, not before):
   ```bash
   av benchmark --markdown development/BENCHMARKS.md
   python scripts/append_perf_history.py
   ```
   Commit the updated `development/perf-history.json` and `development/BENCHMARKS.md`
   alongside the release commit — the `gate` job below fails the release if
   `perf-history.json` has no entry whose `version` matches the tag being released.
4. `git tag vX.Y.Z && git push origin vX.Y.Z`.
5. The [`release.yml`](.github/workflows/release.yml) pipeline then automatically runs a
   **`gate` job first** that every publish job depends on and
   that blocks the release if any of the following isn't true: the stack-free suite
   re-run passes; the tagged commit's `tests.yml` run is green (checked via `gh api`
   check-runs); `development/perf-history.json` has a row for this tag's version (step 3
   above); `development/CHANGELOG.md`'s newest entry is well-formed and names this tag (step 2 above). The gate is **read-only toward
   PRs** — it blocks a publish, it never merges, approves, or opens anything (see
   `tests/test_ci_policy.py`'s standing no-bots/no-auto-merge guard, which this job must
   never violate).
6. Once the gate passes: builds sdist + wheels (cp311–cp314, three OSes) → publishes to
   PyPI via trusted publishing → creates a **GitHub Release for the tag** with
   auto-generated notes (commit highlights + full changelog link) and every wheel/sdist
   attached → pushes `:latest` + version-tagged images (plus the slim `server-*`/`webui-*`
   variants) to GHCR.
7. Installed users pick the update up via `av update` (opt-in silent auto-update exists).

## Hotfix policy

Security/correctness regressions may be released as a PATCH off the current `master`
(there are no long-lived maintenance branches yet); they skip the grace-window rules but
never reintroduce removed surfaces.

## v1.7.1 (PATCH, see development/CHANGELOG.md Phase 77)

No new command, flag, state file, JSON field or exit code. `flush_pending_push` treats a lost ref compare-and-swap as delivered when the commit is the server's ref or one of its ancestors in the local history.

## v1.8.0 (MINOR, see development/CHANGELOG.md Phase 78)

Additive only. New commands: `av migrate`, `av hardware`, `av inspect`, `av units`, `av sweep`, `av compare`, `av card`, `av repro` and the domain heads `av aero`, `av physics`, `av math`, `av quant`; new flags `av diff --content/--rtol/--atol/--device/--max-arrays` and `av test --workers`; an optional `content` block and `notebooks` list in the semantic-diff data and an unhashed `precision` block in `env snapshot`; `.av/sweeps/`; `AV_PROFILE` and `AV_NATIVE_THREADS_MAX`; SDK methods `sweep_create`, `sweep_run`, `card`, `repro_check`, `quant_metrics`, `quant_backtest`. No envelope field, exit code or `.avh` field changed or was removed.

## v1.9.0 (MINOR, see development/CHANGELOG.md Phase 79)

Additive only. New commands: `av tag`, `av show`, `av revert`, `av reset`, `av reflog`, `av remote`, `av ls-files`, `av ls-tree`, `av completion`, `av help`, `av prove` (dev-only, like `test`), `av tenant list|show|update|suspend|resume`, `av user show|delete`, `av role show|create`; new flags `--remote NAME` on `push`/`pull`/`fetch`/`clone`, `av audit verify --expect-last-hash`, and on the dev-only `av test`: `--formal --meta --properties --impacted --new --where --repeat --slowest --light-hypothesis --junitxml`. New schemas `tag-1.0`, `show-1.0`, `reflog-1.0`; extra `push`/`fetch` fields and `audit verify` `last_hash`/`head_mismatch` keys; `.av/pending_tags`, `.av/logs/`; revision syntax (`HEAD~N`, `REV^`, tags, short hashes) on every rev-taking command. New HTTP routes: `GET/PATCH /api/tenants/{ref}`, `POST /api/tenants/{ref}/suspend|resume`, `GET/DELETE /api/users/{id}`, `GET /api/roles/{ref}`, `POST /api/roles`; migration `0018` (`refs.kind/meta`, `tenants.suspended_at`, `users.deleted_at`). Env: `HYPOTHESIS_PROFILE`, `AV_SANITIZE`, `AV_ELAN_HOME`. Deprecated until v2.0.0: the top-level `add-user`, `list-users`, `remove-user` (use `av auth ...`). Exit codes are unchanged; the CI workflows, the docs site and the Docker Hub mirror (`12leon/aether-vault-engine`) are not part of the compatibility surface.

## v1.10.0 (MINOR, see development/CHANGELOG.md Phase 81)

Additive except for the Docker clean-up, which the project owner decided with no external users. New commands: `av docs sync|--check`, `av secrets seal|unseal|status`, `av audit anchor`, `av tenant entitlements show|set`, `av webhooks purge`, `av lessons search`; new flags `av audit verify --anchors`, `av admin backup create --encrypt/--sign-key`, `av admin backup restore --allow-unsigned/--trusted-key`, `av registry export --sign-key`, `av registry restore --allow-unsigned/--trusted-key`, `av token create --no-expiry`, `av budget consume --auto-stop`, `av incident rollback --all/--model-to`, `av benchmark --repeat` now defaults to 5. New JSON fields: `stopped_runs`, `action_log_object`, `signed`, `signature`, `encrypted`, entitlement fields on tenants; new error `entitlement_denied` (HTTP 403, CLI exit 20). New routes: `POST /api/improvers/{id}/promote`, `GET /api/improver-promotions`, `GET /api/lessons`, `GET /api/admin/audit/anchor`, `GET|PUT /api/tenants/{ref}/entitlements`, `DELETE /api/admin/webhook-deliveries`. New environment variables: `AV_AUTH_RATE_LIMIT`, `AV_TOKEN_DEFAULT_TTL_DAYS`, `AV_ACTION_LOG`, `AV_MAX_TREE_ENTRIES`, `AV_MAX_METRICS`, `AV_MAX_TAGS`, `AV_MAX_MESSAGE_CHARS`, `AV_SECRET_KEY`, `AV_SSO_LINK_BY_EMAIL`, `AV_BACKUP_PASSPHRASE`, `AV_AUDIT_SIGNING_KEY_PATH`, `AV_SECRETS_KEY`, `AV_FSMONITOR`; `AV_WEBHOOK_DISABLE_AFTER` now defaults to 20. Alembic head `0019`. Behaviour changes inside existing contracts: new user tokens expire after 90 days unless `--no-expiry`, `registry restore` and `admin backup restore` refuse unsigned archives unless `--allow-unsigned`, SSO no longer links a verified-less email to an existing account. Removed: the `server-*` and `webui-*` image tags, the unset-role auto-detect in the engine entrypoint, `av doctor --compose` and the migration page; `AV_ENGINE_ROLE` stays.

## v1.11.0 (MINOR, see development/CHANGELOG.md Phase 82)

Additive: new commands (accounts, plans, billing, licenses, owner, teamwork, storage), exit codes 23 and 24, new HTTP routes and database
migrations 0020-0024. Existing commands, JSON shapes and a default self-hosted install behave as before. Security fixes tighten who may
call tenant, role and token routes and let the `reader` role no longer push.

## v1.12.0 (MINOR, see development/CHANGELOG.md Phase 83)

Additive, with fail-closed defaults for security: the registry recomputes a pushed commit's hash and refuses unsafe tree paths (422), a
duplicate hash with different content answers a JSON 409 `commit_conflict`, the CAS object id now covers a signed object's signature
(unsigned objects keep their ids), `av sandbox run --driver` is required (the SDK's `sandbox_run(driver=...)` too) and the result gains
an `isolation` field, `av replay-actions --execute` needs `--driver` and a trusted signature, `av webui` opens `#handoff=<code>` instead
of `?av_token=`, the Helm chart defaults to one replica and `auth.requireAuth: true`, and the engine image runs as uid 10001. New
routes: `POST /api/auth/handoff`, `/redeem`, `/refresh`. New env vars: `AV_VERIFY_COMMIT_HASH`, `AV_MAX_PATH_LEN`, `AV_MAX_PATH_DEPTH`,
`AV_MAX_COMPONENT_LEN`, `AV_MAX_PIECES`, `AV_MAX_COMMIT_BODY_BYTES`, `AV_CAS_SHARED_ACK`, `AV_SANDBOX_ALLOWED_ROOTS`,
`AV_K8S_NETWORK_POLICY`, `AV_TRUSTED_KEYS`. A deployment relying on the old behavior (anonymous chart, root image, `local` as the sandbox default)
sets the matching value explicitly.

## v1.13.0 (MINOR, see development/CHANGELOG.md Phase 84)

Additive: object compression, off by default. When on (`av config --compression on`, `--compress` on `init`, `clone`,
`commit`, `push`, `pull`, `fetch`, `checkout`, `merge`, `watch`, or `AV_COMPRESS=1`), objects of 1 MiB or more are stored
compressed in `.av/objects` (the object id stays the sha256 of the raw bytes; older clients cannot read a compressed local
store, `av gc --decompress` makes it readable). `GET /api/health` lists `object_encodings`; uploads accept
`X-AV-Object-Encoding: avz1`, downloads send it when asked with `X-AV-Accept-Object-Encoding: avz1`; `av gc` gains
`--compress` and `--decompress`. The SAML logout route accepts the IdP's signed LogoutRequest and evicts cached sessions.
SSO redirects now go to a fixed table of web UI routes, SCIM `204` answers carry no body, and mail templates are an
allow-list. New env vars: `AV_COMPRESS`, `AV_SERVER_COMPRESS`.

## v1.14.0 (MINOR, see development/CHANGELOG.md Phase 85)

Additive: exit codes 25 `format_unsupported`, 26 `integrity_failed`, 27 `edition_required`; commands `edition`,
`capabilities`, `upgrade`, `fsck`, `gc --local`, `merge --resolve/--continue/--abort`; `av diff [[A] B] [-- PATHS]` with
`artifacts`, `storage` and `files.renamed`; commit rows gain `payload` (migration 0025); object downloads are resumed with
`Range`. `av diff REF` now compares REF with its parent (it was ignored before). Tokens are no longer sent over plain
http to another machine without `--allow-insecure-auth`. A repository may hold `.av/journal`.

## v1.16.0 additive surfaces (AV Driver 1.1.0, migration and plugins)

- Exit codes 30 `migration_incomplete` and 31 `plugin_refused`.

## v1.15.0 additive surfaces (AV Driver 1.0.0)

- New commands `av driver`, `av fs` and `av quiet`; exit codes 28 `driver_required` and 29 `mount_failed`.
- `av_sdk.storage` contract 1.0; Driver IPC protocol 1; `driver-*-1.0` schemas.
- Commit entries may carry `blocks`; older clients and registries ignore it.
- The Driver has its own version and `driver-v*` tags and works with `aether-vault-lite>=1.15,<2`.

## Editions and packages

Two distributions share every version number. `aether-vault-lite` holds all the code and only the local dependencies.
`aether-vault` holds no code of its own beyond the `av_main` marker, pins `aether-vault-lite==` the same version, and adds
the server dependencies and every optional extra (`[sign]` is in both; `[main]` is an alias of the plain install, `[all]`
is every extra). Upgrading from 1.13 or older needs `pip uninstall -y aether-vault` once.

## Repository format

`.av/config` carries `format` (a missing key means 1) and optionally `min_client`. A newer `format` or `min_client` lets
read commands work and refuses every write with `format_unsupported` (25). New metadata is additive: older data is never
rewritten and unknown keys are kept. An unavoidable incompatible change would need an explicit, backed-up migration.

## Release pipeline

- A release is one manual step: push a version tag, `git tag v0.1.0 && git push origin v0.1.0`. `.github/workflows/release.yml` runs only on `v*.*.*` tags, never on a plain push.
- No manual version bump: `pyproject.toml` reads the version from the tag via `setuptools-scm`.
- The workflow runs the test suite first (a failure blocks the release), publishes to PyPI with Trusted Publishing (OIDC, no stored token), builds and pushes the engine image to `ghcr.io/leon1706-lol/aether-vault-engine` (version tag and `:latest`, mirrored to `12leon/aether-vault-engine` when `DOCKERHUB_USERNAME`/`DOCKERHUB_TOKEN` are set), and attaches the SBOM and provenance attestations to the GitHub release.
- One-time setup before the first tag: create a Trusted Publisher on pypi.org for `leon1706-lol/Aether-Vault` with the `release.yml` workflow, and after the first tag check the repository's Packages tab and make `aether-vault-engine` public so `docker pull` works for everyone.
