# av_server

Owns the FastAPI content-addressable storage registry every `av` client talks to:
object upload/download, commit & ref sync, runs/events/webhooks, project discovery,
dashboard APIs, admin GC + audit, and the delivery ledger with its retry worker.
Deployed inside the engine container (see `docker/README.md`) or bare-metal with a
writable `AV_DATA_DIR`.

- `app.py` - the application: middleware (token, rate limit, CORS), the order of the routes, and the routes that write
  no audit row. `server.py` is only the old name: `av_server.server:app` and every name it had still work.
- `routes/` - one file per topic: `system`, `objects`, `commits`, `repository` (refs, stats, GC, sync, projects,
  dashboard), `events`, `webhooks`, `tenants`, `users`, `sso_providers`. The routes
  of a feature live with its area in `av_areas/<area>/server/`.
- `services/` - what several routes share: `auth`, `events` (events, webhook delivery and retry), `trees`, `store`,
  `limits`, `quota`, `runs`, `cursors`, `background`, `settings`, `idle`.
- `audit.py` - the one audit writer; `callers.py` - who is asking and what they may do.
- `models/` - SQLAlchemy schema, one file per topic: `DBObject`, `DBTree` (per-layer + per-chunk
  manifests), `DBCommit` (`extra_parents`, `signature`/`env_snapshot_id`),
  `DBRef`, and `DBRun` (incl. `policy_outcome`)/`DBRunCommit`/`DBEvent`/`DBWebhook`/
  `DBAuditLog` (with `status_code`)/`DBWebhookDelivery`.
- `storage.py` - `CASStorage` filesystem shards, hash-verified streaming writes;
  legacy fallback when the DB is empty.
- `redis_cache.py` - RedisBloom O(1) existence filter; degrades to DB-only checks.
- `database.py` - async engine/session setup; schema owned by Alembic, applied at
  startup; legacy volumes adopted zero-touch (missing tables created, column drift
  healed, chain stamped).
- `migrations/versions/` - the append-only revision chain; never edit an applied
  migration, always append.
- `rate_limit.py` - fixed-window limiter; GC bucket on by default, data plane opt-in.
- `identity.py` - `Principal` resolution: the DB-backed identity/RBAC layer every
  enterprise surface (RBAC checks, tenancy enforcement, audit attribution) reads,
  alongside the existing `.env`-based `AV_API_TOKEN`/`AV_AUTH_USERS` credentials.
- `audit_chain.py` / `audit_signing.py` - the canonical audit-log hash-chain formula
  (shared by migration `0016` and `database.py`'s runtime listener) and optional
  server-side ed25519 signing of the chain (one keypair per deployment, fails soft
  when unconfigured).
- `device_flow.py` - Redis-backed device-code flow state for `av login`'s CLI polling.
- `metrics.py` - in-process Prometheus text-exposition metrics (per-process only, no
  cross-replica aggregation).
- `sso_oidc.py` / `sso_saml.py` - OIDC (PKCE) and SAML 2.0 SP protocol mechanics;
  `sso_common.py` holds the session-issuance/JIT-provisioning/group→role logic shared
  by both. `sso_crypto.py` encrypts provider client secrets at rest.
- `scim.py` - SCIM 2.0 (RFC 7643/7644) provisioning under `/scim/v2`.

## API notes

- Commits push AFTER their objects (tree rows reference object hashes); duplicate
  pushes are idempotent 409s - but an IntegrityError is re-checked before being mapped
  to 409, so FK violations still surface honestly.
- Merge commits store `parents[0]` in `parent_hash` + the rest in `extra_parents`;
  read endpoints reconstruct the full `parents` array.
- Refs are namespaced `<project_id>/<branch>`; `/api/refs?project_id=` filters the prefix.

## Accounts, plans and selling (v1.11.0)

`accounts.py`, `passwords.py`, `oauth_login.py`, `mailer.py` (sign-up and sign-in) · `plans.json`, `pricing.py`, `plan_rules.py`, `plan_state.py`
(prices and what a workspace may do) · `billing/` (Stripe, Paddle, fake) · `licenses.py`, `license_check.py` · `trials.py`, `usage.py`, `jobs.py` ·
`platform_admin.py`, `support.py`, `owner_tool.py`, `price_book.py`, `launch_check.py` (owner and admin) · `collab.py`, `alerts.py`,
`org_rules.py`, `own_storage.py`, `public_pages.py` (plan features).

`holds.py` and `trash.py` are the checks every deletion path runs (a held project, a trashed one, what is due for purging);
their routes, like the audit trail's and the evidence pack's, are in `av_areas/governance/server/`.
Migrations and webhooks (routes and tables) are in `av_areas/integrations/server/`.
