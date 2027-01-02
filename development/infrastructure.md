# infrastructure

How to run Aether-Vault's Docker stack: what runs, how to start it, what to configure, and how to verify each piece. Architecture contracts live in [architecture.md](architecture.md); this file stays operational.

Stack components (ONE image, ONE container for the product):

- `aether-vault-engine` — ONE container running ALL subservices: FastAPI CAS registry on :8000 AND the Next.js dashboard on :3000, dispatched/supervised by `docker/engine-entrypoint.sh` (`AV_ENGINE_ROLE=all|server|webui`; default `all`). Image: built from the root Dockerfile (dev compose) or `ghcr.io/leon1706-lol/aether-vault-engine:latest` (release compose; mirrored to `12leon/aether-vault-engine` on Docker Hub when the repo has the `DOCKERHUB_USERNAME`/`DOCKERHUB_TOKEN` secrets, description in `docker/DOCKERHUB.md`). Legacy per-service containers (pinned to the historical, now-removed `aether-vault-server`/`-webui` alias tags) keep working via entrypoint role auto-detect.
- `db` — PostgreSQL 15 persistence (image `postgres:15-alpine`, container `aether-vault-db`)
- `redis` — RedisBloom existence cache (image `redis/redis-stack-server:latest`, container `aether-vault-redis`)

**Naming convention**: every container is prefixed `aether-vault-*`. This machine also runs the sibling project's containers (`aether-quant-*`) — never share volumes, networks, or compose projects between them, and never "clean up" docker resources by name wildcard across the two stacks.

## Data Flow

One lap through the running stack, so every later command has context:

1. The client hashes and stages files locally into `.av/objects/`, then commits locally.
2. Commits succeed even fully offline — they queue in `.av/pending_push`.
3. On push, objects are batch-checked then uploaded BEFORE commit rows; server tree rows reference object hashes.
4. Postgres persists Merkle trees, project-scoped refs, and metrics; RedisBloom caches object existence; shards land on the `vault_data` volume.
5. Dashboards, `av clone`, and `av pull` read all of it back through `/api/*`.

## Starting the stack

Start Postgres + Redis first; the engine brings registry AND dashboard up together:

```bash
docker compose up -d db redis aether-vault-engine
```

This dev compose deliberately maps `5432` and `6379` to the host so `tests/test_server.py` can connect directly from localhost. The RELEASE compose at `python/av_cli/docker/docker-compose.release.yml` removes those mappings on purpose — do not port them back.

```bash
curl http://localhost:8000/api/health   # registry leg
curl -sf http://localhost:3000/ >/dev/null && echo webui-ok   # dashboard leg
```

**Verified directly:** the engine healthcheck checks BOTH legs in one container — since V1.6.3 through `/engine-healthcheck.sh` (bash `/dev/tcp` GETs against `:8000/api/ready` and `:3000/`, role-aware, no python/node process forked per tick; previously a python-urllib + node-fetch pair every 10 s), `start_period: 40s`, interval `${AV_HEALTHCHECK_INTERVAL:-30s}`.

End users on Local mode never run any of this by hand — `av init` detects whether the backend is missing, unbuilt, or stopped and starts it automatically.

**Ops measurement task (not a feature):** if benchmark #5 (cold clone / first pull) ever reads "capture pending" in the README comparison table, capture it by running `av benchmark --markdown` against this live stack and pasting the result into [BENCHMARKS.md](BENCHMARKS.md). CI automates the other live-path verifications (server-tests/webui-e2e run on every push); this manual capture is the one remaining one-off.

## Starting the Web UI

Prefer the CLI entry point; it checks before it rebuilds:

```bash
av webui              # opens http://localhost:3000; skips rebuild if already healthy
av webui --rebuild    # force a fresh image after editing webui/ source
```

The fast path matters: a healthy running container goes straight to opening the browser instead of re-running `docker compose` every time. Manual development against hot reload works too:

```bash
cd webui && npm install && npm run dev
```

If Protected mode is active, `av webui` appends a one-time `?av_token=` parameter that `TokenGate` consumes and strips — opening `localhost:3000` by hand shows the token prompt once instead.

## Environment Variables

Set in `docker-compose.yml` / `.env` for the stack; each has a concrete consequence when wrong:

```text
DATABASE_URL   postgresql+asyncpg://av_user:av_password@db:5432/aether_vault
               Wrong host/db name → server fails at init_db during startup, not lazily.
REDIS_URL      redis://redis:6379/0
               Unreachable → existence checks fall back slower; bloom filter init fails.
AV_DATA_DIR    /data   (default)
               Container-oriented default backed by the vault_data volume.
AV_API_TOKEN   (empty/unset = Anonymous mode)
               Set → every route except the auth-exempt paths requires Bearer auth.
AV_AUTH_USERS  (empty/unset = no per-user tokens)
               JSON map {"username": "token", ...}; a Bearer match here authenticates too.
               Invalid JSON fails server STARTUP loudly (never silently Anonymous).
AV_CORS_ORIGINS http://localhost:3000,http://tauri.localhost,https://tauri.localhost,tauri://localhost   (default, desktop app included; comma-separated; "*" reopens all)
               Anything not listed gets no Access-Control-Allow-Origin on responses.
AV_RATE_LIMIT_GC  10/minute   (default)
                Hard cap on the destructive GC endpoint, Anonymous mode included.
AV_RATE_LIMIT_DEFAULT  (empty = data plane unlimited)
                Opt-in cap for every other /api route; bulk uploads burst by design.
AV_MIGRATION_FOUR_EYES  (empty = off)
                =1 → nobody may approve a migration job they requested themselves, or release a legal hold they set.
AV_MIGRATION_LOCAL_ROOTS  (empty = none, worker)
                Folders (separated like PATH) a worker may take jobs from. Without it a job may only name addresses
                on other computers, so that the registry cannot make a worker read its own files.
AV_REGION / AV_WORKER_REGION  (empty)
                Where the registry / a migration worker runs; a company region rule refuses an unknown or unlisted one.
AV_MIGRATION_WORKER  0  (engine image and compose)
                =1 → the engine container also runs `av migrate worker` against itself; needs AV_API_TOKEN. Git sources
                use the image's own git; projects are kept in AV_DATA_DIR/migration-work.
AV_STORE_URL   https://leon1706-lol.github.io/Aether-Vault/store/   (default, client)
                Where `av plugin` reads the signed Plugin Store index.
AV_STORE_ALLOW_PRIVATE  (empty = off)
                =1 → the store address may be an internal one (a company's own store).
AV_STORE_KEY_FILE  (empty = the key shipped with AV)
                Public key that the store index must be signed with (a company's own store).
AV_PLUGIN_ISOLATE  (empty; docker = run plugins from others in a container)
AV_SOURCE_ALLOW_PRIVATE  (empty = off)
                =1 → a mounted `hf://`, `lakefs://` or `oci://` source may be on an internal address.
AV_OCI_USER    (empty = anonymous)
                Registry user for `av fs mount --source oci://`.
AV_OCI_PASSWORD  (empty)
                Its password or token; never written to logs.
AV_OCI_PLAIN_HTTP  (empty = https)
                =1 → the registry has no TLS; credentials still go only to this computer's own address.
AV_GC_GRACE_SECONDS  3600   (default)
               Shrink for drills/E2E; 0 makes freshly uploaded orphans sweepable.
AV_EVENT_RETENTION_DAYS  30   (default)
               Event-stream retention; swept during GC and via DELETE /api/events.
AV_RATE_LIMIT_EVENTS  (empty = unlimited)
               Opt-in cap for the agent event/webhook surface (long-poll loops).
AV_COMMIT_UPLOAD  1   (default)
                =0 → every commit defers upload (queue drains via av push).
AV_AUDIT_LOG  1   (default)
                =0 disables the audit trail inserts.
AV_AUDIT_RETENTION_DAYS  90   (default)
                Audit-trail retention; swept during GC + DELETE /api/admin/audit?before_days=N.
AV_WEBHOOK_MAX_ATTEMPTS  5   (default)
                Webhook delivery attempts before a row dead-letters (status='dead').
AV_WEBHOOK_RETRY_INTERVAL_SECS  30   (default)
                Worker tick interval AND the base of the exponential backoff
                (next_retry_at = now + this * 2^(attempt-1), capped by the var below —
                not a flat retry step, only the base/tick).
AV_WEBHOOK_RETRY_MAX_SECS  3600   (default)
                Ceiling on the exponential backoff above — a delivery never waits longer
                than this between attempts no matter how high the attempt count climbs.
AV_WEBHOOK_DISABLE_AFTER  20   (default; 0 = off)
                Consecutive delivery failures before a webhook auto-disables (active=false
                + disabled_reason set, a webhook_disabled event + audit row emitted).
                `av webhooks enable <id>` re-enables and clears the counter.
AV_ENGINE_ROLE  all   (container-side default)
                Engine dispatch: all | server | webui. Unset means all.
AV_AUTH_RATE_LIMIT  20/minute   (default; "off" or empty disables)
AV_WORKLOAD_TOKEN_LIMIT  300/minute per client address for /api/workload/token ("off" disables)
                Failed authentications per client per window; over the limit the answer
                is 429 with Retry-After (Redis when available, in memory otherwise).
AV_TOKEN_DEFAULT_TTL_DAYS  90   (default; 0 = never)
                Expiry given to new user tokens; `av token create --no-expiry` opts out.
AV_MAX_TREE_ENTRIES  100000   (default; ceiling 1,000,000)
AV_MAX_METRICS  1000   (default; ceiling 10,000)
AV_MAX_TAGS  200   (default; ceiling 1,000)
AV_MAX_MESSAGE_CHARS  20000   (default; ceiling 200,000)
                Per-commit payload caps; a request over the cap is rejected.
AV_SECRET_KEY  (empty/unset = SSO provider secrets are refused; webhook secrets stay plain)
                Key material for encrypting SSO provider secrets and webhook signing
                secrets at rest (webhook values carry the av-enc1: prefix).
AV_SSO_LINK_BY_EMAIL  (empty/unset = never)
                1 → a verified email may link an SSO login to an existing local account.
AV_BACKUP_PASSPHRASE  (empty/unset = backups are not encrypted unless asked for)
                Passphrase for `av admin backup create --encrypt` and restore (scrypt +
                AES-256-GCM).
AV_SECRETS_KEY  (empty/unset)
                Key for `av secrets seal|unseal` of a project's .env.
AV_ACTION_LOG  1   (default; 0 = off)
                Record every mutating command in .av/actions.jsonl.
AV_FSMONITOR  (empty/unset = off)
                1 → the daemon watches the working tree and narrows `status` to changed
                directories (verified against a directory-mtime snapshot).
AV_PIN / AV_OLD_PIN / AV_PASSWORD / AV_TOKEN  (unset = prompt)
                Secrets for `av account` and `av login` in scripts, so they never appear on a command line.
AV_ACCESS_TOKEN / AV_ACCESS_TOKEN_URL  (set by the desktop app)
                A session token for one `av` call, only sent to exactly that registry address.
AV_ALERT_URL  (unset)
                The Slack or Teams webhook for `av alerts add` when --target is not given.
AV_NO_HINTS  (unset = hints at a plan limit, at most weekly, never in JSON or CI)
AV_PROFILE  (unset = "profile" in ~/.aether-vault/config.json)
                The resource profile; `lowmem` lowers workers and buffers.
AV_THREADS  (auto)
                Worker threads for hashing and staging.
AV_LOCK_TIMEOUT  (seconds)
                How long a command waits for the repository lock.
AV_NO_DEFAULT_IGNORES  0
                1 → also walk venv/, node_modules/ and the other default-ignored folders.
AV_PERF_SAMPLES  (auto)
                Sample count of the speed probes.
AV_LICENSE_SIGNING_KEY  (registry)
                Path of the private license signing key, so a paying workspace can download a key for its own server.
AV_PUBLIC_PAGES  0
                1 → public model pages and badges (cloud only).
AV_AUTH_CACHE_TTL_SECS  30
AV_TENANT_STATUS_TTL_SECS  5
                How long the registry caches a token's principal and a tenant's status.
AV_SESSION_TTL_SECS  28800
AV_DEVICE_CODE_TTL_SECS  600
                Lifetime of an SSO session and of a device sign-in code.
AV_NO_STATCACHE  (unset = normal; native launcher)
                1 → never reprint a recorded `status` / `add .`; always ask the daemon.
AV_STATIC_EXPORT  (build time, web UI only)
                1 → `next build` writes a static export (the desktop app) instead of a server.
AV_ENGINE_STOP_GRACE_SECS  25   (default)
                Seconds engine-entrypoint.sh waits after TERM/INT before SIGKILLing a
                still-running subservice. Both compose files set stop_grace_period: 30s
                so Docker's own 10s default doesn't SIGKILL the container first.
AV_ENGINE_RESTART_SUBSERVICE  1 = on   (default)
                role=all: a dying subservice restarts just itself instead of tearing the
                whole engine down. =0 means any child dying takes the whole container
                down, relying on `restart: unless-stopped` instead.
AV_ENGINE_MAX_RESTARTS  5   (default)
                Sliding-window restart budget (paired with the var below) — exceeding it
                shuts the engine down loudly instead of crash-looping forever silently.
AV_ENGINE_RESTART_WINDOW_SECS  300   (default)
                Window the restart budget above is measured over.
AV_REMOTE_URL  (CLI-side) default registry for av clone; else http://localhost:8000.
AV_AUTHOR      (CLI-side) commit author string; defaults to "anonymous".
AV_RUN_ID      (CLI-side) file subsequent commits under this run.
AV_ENV_CAPTURE_VARS  (CLI-side) comma-separated env var names captured into a snapshot's
               HASHED env.env_vars (default: CUDA_VISIBLE_DEVICES,
               PYTORCH_CUDA_ALLOC_CONF, OMP_NUM_THREADS, TOKENIZERS_PARALLELISM,
               HF_HOME, TORCH_HOME). Overrides, not appends, the default list.
AV_PERF_BUDGET_MULTIPLIER  (dev-only, tests/test_perf_gate.py) unset = the built-in
               per-class multipliers (CPU 2.0x, disk 3.0x, +1.5x more on Windows disk).
               Set to a float to override BOTH classes outright (not stack with them) for
               a genuinely slow/noisy machine — one number is the whole story for that run.
AV_ANOMALY_METRIC_JUMP_RATIO  3.0   (default)
               A metric changing by this ratio or more vs. its parent commit emits a
               kind="anomaly" event (type: metric_jump) — see the Anomaly Alerts
               Contract in architecture.md.
AV_ANOMALY_MASS_REWRITE_FILES  200   (default)
               Files added/removed/changed vs. the parent commit's tree at or above this
               count emits an anomaly event (type: mass_rewrite).
AV_ANOMALY_AUTH_SPIKE_THRESHOLD  5   (default)
               Auth failures (401 or scope-denied 403) for the same identifier within the
               window below trips an anomaly event (type: auth_spike); the in-process
               counter then resets so one burst raises exactly one event.
AV_ANOMALY_AUTH_SPIKE_WINDOW_SECS  60   (default)
               Sliding window the threshold above is measured over.
AV_EDITION  selfhosted   (default) or cloud
               cloud refuses to start without AV_TENANCY_ENFORCE=1, AV_CAS_ISOLATION=isolated,
               AV_APP_DATABASE_URL, AV_SECRET_KEY, an https AV_PUBLIC_URL and AV_SMTP_HOST; it turns
               off /docs and anonymous access and serves no pre-tenancy files.
AV_REQUIRE_AUTH  0   (default)
               1 = protected mode without an AV_API_TOKEN: only database tokens and sessions.
AV_BLOCK_PRIVATE_URLS  0   (default; always on in cloud)
               1 = webhook and identity-provider addresses must be public; redirects are not followed.
AV_ACCOUNTS  0   (default; always on in cloud)
               1 = a self-hosted server serves /api/account/* (Cooperation: the first sign-up owns the
               server, everyone else needs a join code).
AV_ACCOUNT_RATE_LIMIT  30/minute   (default; "off" disables)
               Account requests per client; each login name is also limited to 10 a minute.
AV_PUBLIC_URL  http://localhost:8000   (default)
               The server's own address, used in mailed links and sign-in callbacks.
AV_WEBUI_URL  http://localhost:3000   (default)
               Where browser sign-ins and device approvals land.
AV_SMTP_HOST  (unset = no mail; routes that need it answer email_not_configured)
AV_SMTP_PORT  587   (default)
AV_SMTP_SECURITY  starttls   (default) | tls | none (local test inboxes only)
AV_SMTP_USER / AV_SMTP_PASSWORD / AV_SMTP_FROM  (mail login and sender address)
AV_GITHUB_CLIENT_ID / AV_GITHUB_CLIENT_SECRET  (unset = no GitHub sign-in)
AV_GOOGLE_CLIENT_ID / AV_GOOGLE_CLIENT_SECRET  (unset = no Google sign-in)
AV_JOBS  1   (default; 0 = no background job loop)
AV_BILLING_MODE  off   (off|sandbox|live; live also needs a passed `av owner launch-check`)
AV_BILLING_PROVIDER  stripe   (stripe|paddle, for new purchases; each subscription keeps its own)
AV_STRIPE_SECRET_KEY, AV_STRIPE_WEBHOOK_SECRET
AV_PADDLE_API_KEY, AV_PADDLE_WEBHOOK_SECRET, AV_PADDLE_PRODUCT_ID
AV_PADDLE_WEBHOOK_TOLERANCE  5   (seconds, Paddle's recommendation)
AV_ACADEMIC_DOMAINS_FILE  (one domain per line; a listed email gets the academic discount at once, others are reviewed)
AV_PLAN_CACHE_SECS  10   (how long a workspace's plan is cached)
AV_OWNER_KEY / AV_OWNER_CODE / AV_OWNER_NEW_KEY / AV_TOTP
               Client side, for scripting `av owner`: the admin key, the mailed code, your own new key, a two-step code.
               Mails, trial reminders, usage snapshots, purges and the cloud's weekly garbage collection.
FORWARDED_ALLOW_IPS  127.0.0.1   (uvicorn's default)
               Behind a reverse proxy set it to the proxy's address, or every visitor shares the
               proxy's rate-limit bucket.
AV_APP_DATABASE_URL  (empty/unset = request-serving sessions use DATABASE_URL)
               Optional second connection string for ORDINARY request-serving sessions
               only — migrations and the two cross-tenant background workers keep using
               DATABASE_URL unconditionally (they need DDL rights / the bypass-RLS GUC).
               Point this at the non-superuser `av_app` role (migration 0015) for RLS to
               actually filter anything — see architecture.md's Tenancy Isolation
               Contract. docker-compose.yml sets this by default for its own topology.
AV_TENANCY_ENFORCE  0 = off   (default)
               1 = the application-level tenant guard + RLS GUC application activate.
               Off means every route behaves as if tenancy didn't exist, regardless
               of tenant_id columns existing on disk.
AV_CAS_SHARED_ACK  1 = accept AV_TENANCY_ENFORCE=1 with AV_CAS_ISOLATION=shared (any tenant that knows an
               object's hash can read it). Without it that combination refuses to start, as does
               enforcement without a non-superuser AV_APP_DATABASE_URL role.
AV_VERIFY_COMMIT_HASH  1 = the registry recomputes every pushed commit's hash (default); 0 = trust the client (diagnostics only).
AV_MAX_PATH_LEN / AV_MAX_PATH_DEPTH / AV_MAX_COMPONENT_LEN / AV_MAX_PIECES  4096 / 64 / 255 / 200000: bounds on a pushed tree.
AV_MAX_COMMIT_BODY_BYTES  134217728 (128 MiB): largest accepted commit push.
AV_SANDBOX_ALLOWED_ROOTS  path list; the Kubernetes driver mounts host paths only below these (none = no host mounts).
AV_K8S_NETWORK_POLICY  preprovisioned = the operator supplies the deny-all policy `av-sandbox-deny-all`; default = the driver applies one per job.
AV_TRUSTED_KEYS  comma-separated public keys (hex) whose signed action logs `av replay-actions --execute` may run.
AV_CAS_SHARED_ACK  1 = accept AV_TENANCY_ENFORCE=1 with AV_CAS_ISOLATION=shared (any tenant that knows an
               object's hash can read it). Without it that combination refuses to start, as does
               enforcement without a non-superuser AV_APP_DATABASE_URL role.
AV_VERIFY_COMMIT_HASH  1 = the registry recomputes every pushed commit's hash (default); 0 = trust the client (diagnostics only).
AV_MAX_PATH_LEN / AV_MAX_PATH_DEPTH / AV_MAX_COMPONENT_LEN / AV_MAX_PIECES  4096 / 64 / 255 / 200000: bounds on a pushed tree.
AV_MAX_COMMIT_BODY_BYTES  134217728 (128 MiB): largest accepted commit push.
AV_SANDBOX_ALLOWED_ROOTS  path list; the Kubernetes driver mounts host paths only below these (none = no host mounts).
AV_K8S_NETWORK_POLICY  preprovisioned = the operator supplies the deny-all policy `av-sandbox-deny-all`; default = the driver applies one per job.
AV_TRUSTED_KEYS  comma-separated public keys (hex) whose signed action logs `av replay-actions --execute` may run.
AV_RATE_LIMIT_BACKEND  memory   (default)
               memory = today's in-process WindowRateLimiter (correct at N=1 replica,
               silently wrong under N>1 — see the HA Contract). redis = one shared,
               atomically-incremented limit across every replica; fails OPEN on a Redis
               error, same posture as the Bloom filter.
AV_AUTH_SPIKE_BACKEND  memory   (default)
               Same memory/redis choice as AV_RATE_LIMIT_BACKEND, for the auth-spike
               anomaly counter specifically (AV_ANOMALY_AUTH_SPIKE_THRESHOLD above).
AV_CAS_ISOLATION  shared   (default)
               shared = one global CAS dedup domain. isolated = physically separate objects/trees per tenant on
               disk AND in the Bloom filter — real cost: cross-tenant dedup is lost
               entirely (intra-tenant dedup is unaffected). See architecture.md's
               Per-Tenant CAS Isolation Contract before flipping this on a deployment
               with existing data.
AV_AUDIT_SIGNING_KEY_PATH  (empty/unset = chain-hashing only, no signing)
               Path to (or where to generate) this server's ed25519 audit-signing
               keypair. Once set, every NEW audit row is additionally signed;
               pre-existing rows and any row written while unset simply have
               signature=NULL, which never blocks chain verification.
AV_SHA256_BACKEND  auto   (default; CLI-side, aether_core)
               Forces the SHA-256 compression backend: auto | scalar | sha-ni | arm-sha2.
               An unsupported/failing choice is silently ignored (falls back to normal
               auto-detection) — a hashing path this central must never hard-fail on a
               bad diagnostic request. `aether_core.hash_backend()` / `av doctor` report
               which one is actually active. See src/README.md.
AV_HTTP_TIMEOUT  120  (default seconds; CLI-side, VaultClient)
               Read timeout for every registry request except the health probe (fixed 2s)
               and `av gc` (fixed 300s, GC is known-slow) — both untouched by this var.
               Connect timeout is a fixed 5s, not overridable.
AV_NO_UPDATE_CHECK  (unset = normal caching behavior)
               1 → `check_for_update()`/`maybe_auto_update()` return immediately (and no background update starts), no PyPI
               call, regardless of the user config's cache state. For `av init`/`av
               benchmark`'s init row — a routine command's own update check shouldn't
               skew a timing meant to compare against tools that never make one.
AV_COMPRESS  (unset = off; CLI-side)
               1/on → objects of 1 MiB or more are stored and sent compressed; 0/off → raw. Unset follows
               `av config --compression` (off by default). `--compress/--no-compress` on a command sets it for
               that command. Compressed objects stay readable either way; `av gc --compress/--decompress` converts.
AV_SERVER_COMPRESS  (unset = off; server-side)
               1 → the registry stores uploaded objects of 1 MiB or more compressed on its own disk. Downloads and
               object ids are unchanged, quotas count the raw size, and a workspace's own bucket gets raw bytes.
AV_QUIET  (unset = the `av quiet` setting; on | off overrides it, for scripts and tests)
AV_WORKLOAD_ISSUER_ALLOW  (unset = public addresses only; host names of cluster token issuers the server may reach)
AV_DRIVER_CPU  (unset = auto; AV Driver) `scalar` uses only the portable processor kernels and one hashing thread.

AV_DRIVER_FASTREAD  (unset = on; AV Driver) `off` answers every mount read in Python instead of the compiled read path.
AV_DRIVER_PASSTHROUGH  (unset = the `fs.passthrough` setting; AV Driver, Linux) `1` hands whole cached files to the kernel.
AV_REQUIRE_DRIVER_NATIVE  (build only) `1` fails a Driver build whose compiled read path does not compile; release builds set it.
AV_DRIVER_TRACE  (test only, source checkout only) the cache appends what it did with each object to this file,
checked by av_driver.core.trace.check.

AV_DRIVER_HOME  (unset = ~/.aether-vault/driver; AV Driver)
               Moves the Driver's folder (config.json, state.json, cache, overlays, logs, and the runtime's endpoint and
               secret). Tests always set it; the Driver never touches a repository's `.av`.
AV_DRIVER  (unset = normal; AV Driver)
               off → the Driver never starts and every starter refuses with exit 28, whatever its saved state says.
AV_DRIVER_IDLE_SECONDS  (unset = 300; AV Driver)
               How long the runtime waits with no request and no mount before it ends by itself.
AV_NO_DAEMON  (unset = normal; CLI-side)
               1/true/yes → the daemon path is never even considered, this invocation and
               every spawn decision (`enabled_mode()` returns "never" unconditionally,
               overriding everything below). The one hard, unconditional escape hatch.
AV_BLOCKLISTS  (unset = off; CLI-side)
               on → files over 16 MiB get a per-block checksum list at commit, so AV Driver can verify and fetch them in parts.
               On by default; `off` stops them. Also per repository: `av config --blocklists off`.
AV_DAEMON  (unset = per-repo default; CLI-side)
               0/false/no → "use_only" (use an already-running daemon for this repo, but
               never auto-spawn one). 1/true/yes → "auto_spawn" this invocation regardless
               of `.av/config`. Unset falls through to `.av/config`'s `"daemon":{"enabled"}`
               (true/false/absent), and absent means **auto_spawn — the default since
               V1.6.0** (V1.5.0 defaulted to "use_only"). See daemon_common.enabled_mode()'s
               own docstring for the full precedence order.
AV_DAEMON_DEBUG  (unset = silent; CLI-side, daemon_client.py)
               Non-empty, non-"0" → prints `[av daemon] ...` diagnostics to stderr for every
               daemon-path decision (state file missing, connect failed, MAC mismatch, ...).
AV_COMMIT_INTENT  (unset; client-side, daemon_client.py, V1.10.0)
               32 lowercase hex chars naming one commit attempt. The native launcher sets it so a Python
               fallback after a lost daemon reply reuses the same idempotency key; users never need to.
AV_DAEMON_TRIM_SECS  30  (default seconds; daemon-side, daemon.py, V1.6.1)
               Idle threshold (separate from the 900s idle-timeout shutdown) after which the
               daemon's own watchdog releases what it can back to the OS
               (aether_core.release_pool()/gc.collect()/malloc_trim on glibc Linux) — once
               per idle stretch, re-armed only by the next served request. Malformed values
               fall back to the default rather than erroring. See architecture.md's Daemon
               Contract "Idle trim" paragraph.
AV_COVERAGE_CONCURRENCY  (unset = greenlet; test-only)
               How coverage follows code besides threads (`[tool.coverage.run]`). The Windows test job sets
               `thread`: greenlet tracing can spin there with Python 3.11.
AV_TEST_LAUNCHER  (unset = shutil.which("av-native"); test-only)
               Explicit path to a built native launcher exe, for `tests/test_launcher_native.py`
               (and anyone poking at it manually) when it isn't on PATH under the default name.
AV_NO_NATIVE_NET  (unset = native paths on)
               Any value → `av commit`/`clone`/`pull`/`fetch` and `Repo.fetch()` use the Python path only.
AV_LAUNCHER_TRACE  (unset = silent; native launcher only)
               1 → the native launcher prints one `[av-native] ...` line per decision point
               to stderr (which fallback reason fired, connect/send/recv outcomes). Never
               enabled by default; see src/launcher/README.md.
AV_LAUNCHER_EXE / AV_LAUNCHER_REPO / AV_LAUNCHER_DAEMON_RESULT  (internal — set BY the
               native launcher on its own fallback exec, read by daemon_client.py; not
               meant to be set by a user or script). See src/launcher/README.md's
               "discovery-file protocol" section for the full handshake these implement.
AV_PYTHON  (unset = normal interpreter search; native launcher only)
               Explicit interpreter path the native launcher's fallback exec should use
               instead of searching for `av-py.exe`/`python.exe` next to itself.
AV_REQUIRE_LAUNCHER  (unset = best-effort; build-time only, setup.py, V1.6.1)
               1/true/yes → a native-launcher compile failure re-raises instead of silently
               falling back to the pure-Python `#!python` shim, so the build fails loudly
               with the real compiler diagnostic. Set in release.yml's CIBW_ENVIRONMENT and
               tests.yml's launcher-native-posix job — never set for an ordinary dev
               `pip install -e .`, where a broken/missing toolchain must still leave a
               working `av-py`. See Probleme.md #168 for the bug this exists to catch loudly
               instead of silently.
AV_STAGE_FUSED  1  (default; CLI-side, core.py's _compute_stage_result)
               0/false/no → both fused single-read staging paths revert to their legacy
               multi-pass equivalents: CDC-chunked artifacts (av add) use
               chunk_and_hash_file (two read passes) + a third Python-side write pass
               instead of aether_core.stage_cdc; .safetensors layer-splitting uses
               split_and_hash_safetensors (fully parallel but still per-layer re-reads)
               + a further Python-side per-layer write pass instead of
               aether_core.stage_safetensors. An escape hatch for diagnosis, not because
               of open correctness doubt -- each fused function shares its cut/boundary
               logic with (stage_cdc/chunk_and_hash_file's CdcCutter) or is validated
               against (stage_safetensors vs. split_and_hash_safetensors) its legacy
               counterpart and is proven byte-identical per chunk/layer
               (tests/test_core.py, tests/test_staging_internals.py). Each fused path also
               falls back to its own legacy path automatically on any exception for that
               one file (e.g. stage_safetensors on overlapping declared layer ranges,
               which its single sequential pass can't represent but the legacy fully-
               parallel per-layer re-read handles fine) -- this env var forces that same
               fallback for every file, not just the ones that hit an exception.
AV_STAGE_BUFFER_MB  32  (default; CLI-side, core.py's _stage_buffer_cap_bytes,
               consumed by aether_core.stage_safetensors's buffer_cap_bytes param)
               Bounds how large a single safetensors layer's bytes are held in memory
               during fused staging before falling back to streaming straight to a temp
               file on disk. A layer at or under this size accumulates in memory (like
               stage_cdc's own chunk buffer) and is published once complete; a layer over
               it streams to objects_dir/.stage-tmp.<n> as its bytes arrive (its final
               content-addressed path isn't known until its hash completes) and is renamed
               into place, or discarded on a dedup hit, only then. Invalid/non-numeric
               values fall back to the default rather than raising.
AV_DB_POOL_SIZE  10  (default; server-side, database.py)
               SQLAlchemy async engine pool_size, applied to both `engine` and `app_engine`
               (same physical database either way). SQLAlchemy's own default is 5 -- tight
               for a single-worker uvicorn process serving many concurrent request sessions.
AV_DB_MAX_OVERFLOW  20  (default; server-side, database.py)
               SQLAlchemy async engine max_overflow, same two engines as above. SQLAlchemy's
               own default is 10.
AV_UVICORN_WORKERS  1  (default, unchanged behavior; docker/engine-entrypoint.sh)
               Passed straight to `uvicorn --workers`. Each worker beyond the first is a
               SEPARATE process with its own in-memory state (the default in-process
               WindowRateLimiter's buckets, the webhook queue-depth metric, ...) -- the
               identical failure mode the HA Contract already documents for N>1 container
               replicas, just within one container. `AV_RATE_LIMIT_BACKEND=redis`/
               `AV_AUTH_SPIKE_BACKEND=redis` exist specifically to make that state correct
               across workers/replicas either way.

# --- V1.6.3 footprint knobs (see development/MEMORY.md for the measured envelope) ---
AV_UVICORN_LIMIT_CONCURRENCY  (unset = uvicorn's unlimited; docker/engine-entrypoint.sh)
               Passed as `--limit-concurrency`: requests beyond it get 503 instead of each
               holding a 4 MiB upload buffer + a DB session. The low-memory .env sets 32.
AV_MAX_UPLOAD_BYTES  0  (default = unlimited; server-side, server.py::upload_object)
               Object upload cap. Enforced against Content-Length AND while streaming, so a
               chunked body can't bypass it; 413 with the limit in the detail. Uploads already
               stream to disk in 4 MiB pieces, so this bounds disk, not RAM.
AV_AUTH_CACHE_MAX_ENTRIES  1024  (server-side, identity.py)
               Cap on the principal cache; expired entries are evicted first, then the
               soonest-to-expire. Previously unbounded: every distinct bad token a spraying
               client sent stayed cached as a None principal.
AV_AUTH_SPIKE_MAX_KEYS  4096  (server-side, server.py, memory backend only)
               Cap on the in-process auth-failure window; stale hosts are pruned every 256
               calls regardless. Previously unbounded.
AV_STAGE_WORKERS_MAX  (unset; CLI-side, core.py::effective_stage_workers)
               Hard cap on parallel staging workers. The automatic cap is
               (available RAM - AV_STAGE_RESERVE_MB) // (AV_STAGE_BUFFER_MB + 2), then the
               CPU-based python_pool_size(); this wins when lower. Measured 4 -> 2 workers:
               161 -> 97 MB peak on 8 x 64 MiB safetensors.
AV_STAGE_RESERVE_MB  256  (CLI-side, core.py)
               Free RAM kept out of the automatic worker cap above, so `av add` itself
               never pushes a box at the edge into swap.
AV_DAEMON_SERVING  (internal; set to "1" by daemon.py in each request's env overlay)
               Tells commands they run inside the long-lived daemon -- `add` releases the
               C++ thread pool right after its batch instead of leaving idle threads until
               the trim. Restored with the overlay; never set by hand.
AV_MEMORY_GATE  (unset; tests/test_memory_gate.py)
               "1" runs the peak-RSS gate (opt-in: peak RSS varies 10-20% across
               allocators/runners). The `memory-budget` CI job sets it, warn-only.
AV_MEMORY_BUDGET_MULTIPLIER  1.5  (tests/test_memory_gate.py)
               Scales every budget in speedcheck._MEMORY_BUDGETS_MB for a noisy machine.

# --- compose interpolation vars (all three compose files; put overrides in the .env
# --- next to the file -- there is deliberately NO overlay file, since av's own
# --- `docker compose -f <file>` calls (docker_runtime.py) would drop one) ---
AV_ENGINE_ROLE  all  (compose; was hard-coded "all" before V1.6.3)
               `server` = API only (no Next.js process), `webui` = the reverse.
AV_ENGINE_MEM_LIMIT  768M / AV_DB_MEM_LIMIT  256M / AV_REDIS_MEM_LIMIT  192M
               `deploy.resources.limits.memory` per service. Compose v2 honors these on a
               plain `docker compose up` (no swarm, no --compatibility); docker-compose v1
               ignored them without --compatibility. Caps, not reservations -- the engine
               idles ~210 MB (role=all), Postgres ~95 MB, redis-stack ~22 MB.
AV_PG_SHARED_BUFFERS  64MB / AV_PG_WORK_MEM  4MB / AV_PG_MAINT_WORK_MEM  32MB /
AV_PG_EFFECTIVE_CACHE  256MB / AV_PG_MAX_CONNECTIONS  100
               Passed as `postgres -c ...`. shared_buffers 64MB vs the image's 128MB
               default: this registry's working set is small. max_connections stays at
               Postgres' own 100 because ONE engine process opens two pools (10 + 20 each);
               lower it together with AV_DB_POOL_SIZE/AV_DB_MAX_OVERFLOW.
AV_REDIS_MAXMEMORY  128mb  (compose, via REDIS_ARGS; policy is always volatile-lru)
               volatile-lru on purpose: the Bloom filter key (av:hash_filter, ~1.8 MB at
               1M/0.1%) has no TTL and must never be evicted -- every upload would silently
               fall back to a DB round trip until the next GC rebuild; the TTL'd
               device-code / SAML-replay / rate-limit keys are what gets shed.
AV_HEALTHCHECK_INTERVAL  30s  (compose; was 10s)
               The probe is now /engine-healthcheck.sh (bash /dev/tcp GET, role-aware),
               not a python + node fork per tick.
AV_WEBUI_NODE_HEAP_MB  256  (docker/engine-entrypoint.sh)
               `--max-old-space-size` for the Next.js standalone server; 0 = node's default
               (which sizes the heap to the HOST's RAM and collects late). Measured idle
               ~80 MB, so 256 is headroom, not pressure.
HYPOTHESIS_PROFILE  dev  (tests/conftest.py)
               dev = hypothesis defaults without a deadline; ci = 200 examples, derandomized (CI sets it);
               light = 25 examples (`av test --light-hypothesis`).
AV_SANITIZE    (unset)  (setup.py / CMakeLists.txt)
               e.g. `address,undefined` or `thread`: build aether_core with those sanitizers (Linux/macOS, never MSVC).
               Used by the `cpp-sanitizers` CI job; a normal build never sets it.
AV_COVERAGE   (unset)  (setup.py)
               `1` builds aether_core and the native launcher with gcov instrumentation (Linux/macOS, never MSVC).
               Used by the `cpp-coverage` CI job; a normal build never sets it.
AV_ELAN_HOME   (unset)  (`av prove`)
               Directory of an isolated elan install whose `bin/lake` `av prove` uses, so the Lean toolchain never needs to
               be on PATH. Falls back to `lake` on PATH.
```

**Windows / Docker Desktop:** the container limits above are not what bounds the memory
Docker takes on a Windows host -- the WSL VM (`vmmem`) is. `%USERPROFILE%\.wslconfig` with
`[wsl2]` / `memory=1200MB` / `swap=1024MB`, then `wsl --shutdown`, is the lever; the
reference dev box (3.9 GB) runs the whole stack under it.

**Caution:** `AV_DATA_DIR`'s `/data` default is container-oriented. Bare-metal uvicorn MUST point it at a writable directory, or every object upload fails with PermissionError while `/api/health` stays green — the most misleading failure mode in the project. This exact failure broke CI `webui-e2e` once: uploads 500ed, seed pushes queued offline, the dashboard rendered empty, Playwright failed on element-not-found. Documented in [CHANGELOG.md](CHANGELOG.md); the fix lives as explicit env vars on both uvicorn-starting CI jobs.

## Protected Mode

Protected mode gates every route behind a credential. Manage it entirely from the CLI:

```bash
av auth set-token            # generate + apply + restart the server with it active
av auth set-token <token>    # join a registry someone else already protected
av auth clear                # back to Anonymous everywhere
av auth status               # masked report, never prints the token
```

Per-user tokens live beside the owner's shared secret as `AV_AUTH_USERS` — a JSON
map written to the same `.env` by the same plumbing:

```bash
av auth add-user alice            # generate alice's token, print it once, restart
av auth add-user bob <token>      # specific token instead of a generated one
av auth list-users                # masked overview
av auth remove-user bob           # revoke; last removal drops the line entirely
```

A Bearer token matching EITHER source authenticates; the resolved identity (`owner` for the
shared secret) stamps commits pushed with the default `anonymous` author — explicit
`AV_AUTHOR` values are never overwritten. Both maps are read once at process start; the CLI
restarts `aether-vault-engine` after every change so a fresh process picks them up.

Setting a token writes `.env` next to the compose file and restarts `aether-vault-engine` so the new process picks it up. Restart behavior is safe by construction: `/api/health` stays exempt, so the restarting CLI's own readiness wait never deadlocks behind the gate it just enabled.

Forgot the token? There is no reset flow — re-running `av auth set-token <new-token>` IS the recovery path (per-user tokens rotate via remove-user + add-user).

## Running the Test Suite

Full suite from a source checkout:

```bash
pip install -e .[dev]
pytest tests/
```

Without Docker, live-server tests skip cleanly — `tests/test_server.py` probes TCP reachability of Postgres/Redis (via `AV_TEST_DATABASE_URL` / `AV_TEST_REDIS_URL`) rather than using `importorskip`, so you get a clean skip, not an import error. The CI `server-tests` job provisions both as service containers and runs them for real; the Windows twin starts the runner image's own PostgreSQL (17, so both versions are covered) and installs Memurai via Chocolatey (service containers don't exist on Windows runners).

The `av test` wrapper adds convenience variants:

```bash
av test --cov          # coverage report
av test --speed        # synthetic hot-path benchmark + slowest-test report
av test --webui        # also run the webui Vitest suite (npm test)
```

Web UI units and E2E are separate tiers — E2E needs the live stack plus a built app:

```bash
cd webui && npm test                    # Vitest units, no services needed
docker compose up -d db redis aether-vault-engine
python webui/e2e/seed_data.py           # pushes 2 real commits via the actual av CLI
cd webui && npm run build && npm run start
npx playwright test dashboard.spec.ts weight-diff.spec.ts   # anonymous-mode specs
# then, to exercise Protected mode in the browser, restart the server with
# AV_API_TOKEN/AV_AUTH_USERS set and run: npx playwright test token-gate.spec.ts
```

**Standing rule:** never seed E2E data against a registry holding real work — `seed_data.py` creates its own throwaway repos but still talks to whatever registry is listening on :8000.

### End-to-End Scenario Suite (`scripts/e2e_scenario.sh`)

Product-level flows driven by the real CLI against a real server process — the layer unit and TestClient tests cannot reach. Runs in CI as the `e2e-suite` job; locally it works against any live Postgres:

```bash
AV_TEST_DATABASE_URL=postgresql+asyncpg://... AV_TEST_REDIS_URL=redis://... \
E2E_PSQL_URL=postgresql://... bash scripts/e2e_scenario.sh
```

Phase map: A clone→diverge→conflicting merge→`--theirs`→two-parent push · B offline queue drain across a real restart · C pre-Alembic volume heal + stamp on a real boot · D protected mode with per-user tokens (join/attribution/wrong-token/revocation) · E zero-grace GC sweep · F SDK-driven run/commit lifecycle · G event stream cursor/kind filter · H promotion policy · J signed commits (ed25519 roundtrip, tamper detection, unsigned-ok) · K audit trail filters. Notes for local runs: on Windows use Git Bash (the script converts its temp paths via cygpath), keep psql on PATH, and pass options before the connection URI if calling psql yourself — MSYS-style getopt ignores `-c` after a positional URI.

**Chaos drills, Phases L/M/N:** gated behind `AV_E2E_CHAOS=1`
(default off — the phases above run unaffected without it) so they're opt-in for a local
run and isolated into their own `chaos-drills` CI job rather than folded into `e2e-suite`:
```bash
AV_E2E_CHAOS=1 AV_TEST_DATABASE_URL=postgresql+asyncpg://... AV_TEST_REDIS_URL=redis://... \
E2E_PSQL_URL=postgresql://... bash scripts/e2e_scenario.sh
```
L a real (not simulated) Redis outage: `/api/ready` correctly 503s while `/api/health`
and the write path both keep working (redis_cache.py degrades its dedup-shortcut
optimization gracefully rather than failing the push — see that module's own docstring),
then recovers cleanly once Redis is reachable again · M an unwritable `AV_DATA_DIR`
(the portable, CI-safe equivalent of a full disk — same observable failure: the storage
layer's write call fails): the upload fails honestly, nothing partial lands, the commit
queues locally, and it drains once storage is writable again (skips itself with a clear
message on a filesystem/user that doesn't honor `chmod 555` as unwritable) · N the server
process is `SIGKILL`ed mid-push (no graceful shutdown): `.av/pending_push` survives
intact (proving the atomic temp-file+fsync+`os.replace` write pattern under a real crash,
not just a clean stop — Phase B already covers the clean-stop case) and a later `av push`
fully drains it.

## Orchestrator readiness & liveness

The engine exposes two distinct health routes — conflating them (using one for both
probes) is the single most common orchestrator misconfiguration for this kind of
two-dependency service:

- **`GET /api/health`** — liveness. Answers "is the process alive and able to serve HTTP
  at all" with zero external dependencies (no DB/Redis check) — auth-exempt even in
  Protected mode, so it never deadlocks behind a token gate. A liveness probe should use
  this: if it fails, the process itself is wedged and the orchestrator's correct move is
  to kill and restart the container. It must NOT fail just because Postgres or Redis is
  temporarily down — that's a readiness concern, not a liveness one, and flapping restarts
  of a perfectly-alive process that's waiting on a dependency makes an outage worse, not
  better.
- **`GET /api/ready`** — readiness. Checks DB connectivity, Redis connectivity, and
  `AV_DATA_DIR` writability; returns 503 if any fail. A readiness probe should use this:
  when it fails, the orchestrator's correct move is to stop routing traffic to this pod
  (take it out of the Service's endpoint list) WITHOUT killing it — the process may well
  recover on its own once the dependency comes back, and killing it achieves nothing but
  a pointless restart. Also auth-exempt.

Both routes exist on every target this Dockerfile produces (`all`, `server`) — the `webui`
target has neither (a Node-only container has no DB/Redis to check); point its probes at
the Next.js standalone server's own root path instead, or omit readiness for it entirely
(a webui-only container is either serving requests or it's dead — there's no partial
"waiting on a dependency" state for it the way there is for the registry).

Concrete Kubernetes probe stanzas for the `all`/`server` targets:

```yaml
livenessProbe:
  httpGet:
    path: /api/health
    port: 8000
  initialDelaySeconds: 5
  periodSeconds: 10
  failureThreshold: 3
readinessProbe:
  httpGet:
    path: /api/ready
    port: 8000
  initialDelaySeconds: 5
  periodSeconds: 5
  failureThreshold: 2
```

Drain on rolling update / scale-down: send `SIGTERM` and wait for the container to exit
on its own before `SIGKILL` — set `terminationGracePeriodSeconds` to at least
`AV_ENGINE_STOP_GRACE_SECS` (default 25) plus a small margin, matching this project's own
compose files (`stop_grace_period: 30s`). `engine-entrypoint.sh` forwards `SIGTERM` to
every child and waits up to that grace window for in-flight requests to finish before
force-killing — a shorter `terminationGracePeriodSeconds` than the grace window defeats
that drain and can truncate an in-flight upload. See "Drain under load" in the CI job map
below for the automated proof of this.

## CI Job Map

Every job across all 12 workflow files, grouped by which file defines it. `tests/test_ci_map.py`
parses every workflow's real job ids AND this table's "Job(s)" column and fails if
they ever disagree in either direction — a job added here with no doc row, or a doc row
naming a job that no longer exists, both fail CI. Keep this table's job-id backticks exact.

**`tests.yml`** — runs on every push to `master` and every pull request unless noted:

| Surface | Job(s) |
|---|---|
| A real mount on macOS through FUSE-T and the native launcher there | `macos-native` |
| Installing and removing on macOS (Lite on two Pythons, the Driver with Lite and Main) | `macos-install` |
| The same on Windows; Peak-RSS budgets (`AV_MEMORY_GATE=1 tests/test_memory_gate.py`) + `scripts/rss_scoreboard.py` capture as an artifact and run-summary table — warn-only (`continue-on-error`), never a merge gate | `windows-install` |
| Driver installs on Linux; The `tf.data` adapter with TensorFlow itself, on Python 3.12; Clean install and uninstall on three OSes, Lite and Main; The quick Driver benchmark runs end to end; numbers are kept, and a clear loss against the base commit on the same runner fails | `driver-linux-extra` |
| The migration and chaos drills; Registered-flaky tests only (`tests/FLAKES.md`), non-gating; Peak RSS of status/add/commit/log against `development/memory-budgets.json`; Lean-free formal tests: differential against the committed model outputs, drift, no sorry, inventory | `linux-small` |
| Each as its own step: actionlint and shellcheck, ruff, mypy, OpenTofu, Helm charts, repository guards, the contract matrix and the docs build. OpenTofu reference module formatted and valid (`deploy/opentofu`); `ruff check .` (correctness rules, config in `pyproject.toml`); `mypy --strict` on the SDK and the pure decision modules (`scripts/typecheck.py`); Generated docs reference fresh (`scripts/build_docs.py --check`) + `mkdocs build --strict`; Repo guards: docs links, docs facts, module-has-test, verification matrix, CI map, badges | `checks` |
| Whether a change is pure text, so that the heavy jobs can be left out (`scripts/ci_scope.py`) | `scope` |
| Full stack-free suite, py3.10 + 3.14 (Windows build) | `test-part` matrix (three parts each), summed up by `test` |
| The required check over the parts of `test-part` | `test` |
| Same, Linux (OS-parity twin of `test`), + slowest-25 report | `test-linux-part` matrix (two parts each), summed up by `test-linux` |
| The required check over the parts of `test-linux-part` | `test-linux` |
| Combined coverage of every pytest job (`coverage combine`), the `fail_under` gate, the coverage site and badge input | `coverage` |
| gcov-instrumented native core and launcher; core sources gated at 100% lines | `cpp-coverage` |
| Contract matrix + exit codes + CI policy, as their own named check | `contract-matrix` |
| Per-revision migration upgrade/downgrade/re-upgrade drill (live Postgres) | `migrations-drill` |
| Native `av` launcher POSIX (Linux/macOS) build + real subprocess-vs-daemon tests + wheel-injection check — the only place those code paths are ever compiled/run, this project's own dev box being Windows-only | `launcher-native-posix` matrix |
| `actionlint` + `shellcheck` over every workflow/script | `lint-workflows` |
| Plugins incl. real Lightning + vanilla-PyTorch training loops + signed-commit gate (`[sign]` extra) | `plugin-tests` |
| Airflow, Prefect, Dagster and Ray plugins with the real tools, each set in its own environment | `plugin-tests-heavy` |
| WebUI lint/typecheck/Vitest | `webui-tests` |
| Server live stack (Postgres+Redis): TestClient + real-wire | `server-tests-part` (two parts, each with its own database), summed up by `server-tests` |
| The required check over the parts of `server-tests-part` | `server-tests` |
| OIDC login + device flow against a real Keycloak (`docker-compose.keycloak.yml`, `tests/live_idp`) | `live-idp` |
| A `network: none` sandbox pod cannot reach an in-cluster service on kind + Calico (`tests/live_k8s`) | `sandbox-k8s-live` |
| OIDC against hosted Okta and Entra tenants (`tests/live_idp/test_hosted_oidc.py`); skips with a warning until the `AV_OKTA_*`/`AV_ENTRA_*` secrets exist | `live-idp-hosted` |
| Same, native Windows services | `server-tests-windows-part` (two parts), summed up by `server-tests-windows` |
| The required check over the parts of `server-tests-windows-part` | `server-tests-windows` |
| Product flows via real CLI: merge collaboration, offline drain, legacy upgrade, per-user auth, GC | `e2e-suite` (`scripts/e2e_scenario.sh`) |
| Chaos drills: real Redis outage, unwritable storage, genuinely full filesystem, server killed mid-push | `chaos-drills` (`scripts/e2e_scenario.sh`, `AV_E2E_CHAOS=1`) |
| One build of the engine image, handed to the four jobs that only run it (`driver-k8s-live`, `compat-1-14`, `e2e-engine-smoke`, `preview-env`) | `engine-image` |
| Engine image smoke: role dispatch + dual healthchecks from ONE container; `/api/ready` degrading independently of `/api/health`, killing one subservice restarts only it; a real SIGTERM drain under concurrent load (20 in-flight uploads) all complete cleanly | `e2e-engine-smoke` |
| PR preview environment: local image build + `scripts/release_smoke.sh`, results in the run summary | `preview-env` |
| sdist+wheel build & twine check | `package-build` |
| AV Lite from its wheel and lock on three OSes and two Pythons: no server package, `tests/lite`, footprint, uninstall keeps the repository | `lite-install` |
| AV Main from a wheelhouse, plain and `[all]` | `main-install` |
| A Lite repository upgraded to Main with real packages; records `av benchmark --lite` (not gating) | `lite-upgrade` |
| Wheel install smoke (Linux venv) | `smoke-wheel-linux` |
| Sdist compile-install smoke (Windows venv, MSVC path) | `smoke-sdist-windows` |
| WebUI browser E2E: dashboard, weight-diff, token gate | `webui-e2e` |
| Helm chart schema verification: `helm template \| kubeconform -strict` across 4 value permutations — NOT a real cluster deploy | `helm-lint` |
| AV Driver on a real kind cluster: two namespaces and projects, pod and node-plugin restarts, wrong token (`scripts/csi_e2e.sh`) | `driver-k8s-live` |
| The optional Linux module in virtual machines: two long-term kernels and the newest one with KASAN and lockdep, load cycles, refusals, fuzzing, soak, and the Driver serving through it | `driver-kmod` |
| Line coverage of that module, from a kernel built to record it | `driver-kmod-coverage` |
| The optional Windows filter driver builds with static analysis (never loaded in CI) | `driver-avfltr` |
| A real mount on macOS through FUSE-T (not gating; mounts are labelled preview until it passes) | `driver-macos` |
| The whole Driver suite with real FUSE mounts and a 5-minute soak | `driver-linux` |
| The same with real Dokany mounts on Windows | `driver-windows` |
| The Driver suite on ARM Linux | `driver-arm` |
| The C ABI client under AddressSanitizer and UBSan | `driver-sanitizers` |
| Commits with checksum lists through a real 1.14 registry and client (`scripts/compat_114.sh`) | `compat-1-14` |
| AV Lite against v1.16.0: wheel at most 10% larger, same required packages, no new command, start at most 3% slower (`scripts/lite_limits.py`) | `lite-limits` |
| HA drill: real 2-replica compose topology, killed replica mid-load, webhook double-delivery + rate-limit proofs | `ha-drill` (`scripts/ha_drill.sh`) |
| CI duration/budget dashboard, `.github/ci-budgets.yml`-driven, posts a PR comment | `ci-summary` |
| `aether_core` built with ASan+UBSan (and TSan for the thread pool), native-core tests under the sanitizer | `cpp-sanitizers` |

**`formal.yml`** — push to `master` on the spec or a modelled file, PR on `formal/**`, monthly cron:

| Surface | Job(s) |
|---|---|
| Lean 4 + Mathlib build, no `sorry`, case files regenerated and diffed, axiom check, function inventory | `prove` |

**`fuzz.yml`** — push to `master` on `fuzz/**`/`python/av_cli/**`/`src/**`, PR on `fuzz/**`, nightly cron:

| Surface | Job(s) |
|---|---|
| Atheris over every target in `fuzz/targets.py`, 120 s each | `atheris` matrix |
| libFuzzer C++ harnesses in `fuzz/cpp/` (SHA-256, the CDC cutter), 120 s each | `libfuzzer-cpp` matrix |

**`driver-nightly.yml`** — nightly and weekly cron + dispatch:

| Surface | Job(s) |
|---|---|
| 30 minutes of random mounts, reads, overlays and failures with real mounts (nightly) | `soak` |
| AV Driver filesystem tests over FUSE-T on macOS, a preview (nightly) | `macos` |
| AI-app layouts against the newest huggingface_hub, Ollama and ComfyUI (Mondays) | `apps` |
| 30 minutes of the same with Dokany mounts and then ProjFS mounts on Windows (nightly) | `windows` |

**`mutation.yml`** — weekly cron + dispatch:

| Surface | Job(s) |
|---|---|
| `scripts/mutation_check.py` over the safety, policy, merge and ignore modules, compared with `development/mutation-baseline.json` | `mutate` |

**`pages.yml`** — after the Tests workflow passes on `master`, plus dispatch:

| Surface | Job(s) |
|---|---|
| MkDocs site + coverage HTML + test/coverage endpoint badges, built from the tests workflow's artifacts | `build` |
| Deploy to GitHub Pages | `deploy` |

**`ci-cache.yml`** — Sundays + dispatch:

| Covers | Job |
|---|---|
| Deletes Actions cache entries unused for a week or left by closed pull requests (`scripts/ci_cache_prune.py`) | `prune` |

**`ci-rerun.yml`** — after a `Release` or `Tests` run that did not succeed:

| Covers | Job |
|---|---|
| Starts the failed jobs once more when GitHub had no machine for one of them (`scripts/ci_rerun.py`) | `rerun` |

**`scorecard.yml`** — push to `master`, weekly cron:

| Surface | Job(s) |
|---|---|
| OpenSSF Scorecard, results to the Security tab and the public API behind the README badge | `analysis` |

**`security.yml`** — PR + `push: master` + weekly cron:

| Surface | Job(s) |
|---|---|
| Every lock file and `package-lock.json` against OSV; fails from medium upwards or on an expired exception | `advisories` |
| `pip-audit` (advisory-only) | `python-deps` |
| `bandit` (fails on HIGH severity) | `python-static` |
| `semgrep` `p/python` + `p/secrets` (fails on ERROR severity) | `semgrep` |
| Trivy image scan of the built engine image (fails on HIGH/CRITICAL) | `container-image` |
| `npm audit --omit=dev` (fails on high) | `webui-deps` |
| The OpenSSL built into the Linux wheels is still the newest of its release line | `bundled-openssl` |
| Known vulnerabilities in what the Plugin Store's listed plugins install (weekly too) | `store-plugins` |
| Full-history secret scan, SARIF to the Security tab | `gitleaks` |

**`locks.yml`** — weekly cron:

| Surface | Job(s) |
|---|---|
| Every hash lock compiled with the newest versions | `compile` |
| One review pull request with the new locks, never merged by CI | `propose` |

**`codeql.yml`** — push:master + PR + weekly cron:

| Surface | Job(s) |
|---|---|
| SAST for Python, TypeScript, and the workflow files themselves | `analyze` matrix (`language: python\|javascript-typescript\|actions`) |

**`nightly.yml`** — schedule + `workflow_dispatch` only (never produces a check-run for a
specific commit — see `.github/required-checks.txt`'s own note on why these are excluded
from the release gate):

| Surface | Job(s) |
|---|---|
| In-between Pythons 3.11–3.13 | `compat` |
| C++ core builds on macOS (golden-hash cross-OS fixtures) | `golden-fixtures-macos` |
| AV Driver: 30 minutes of random mounts, edits, damage and killed runtimes (`scripts/driver_soak.py`) | `driver-soak` |
| macOS wheel install smoke | `macos-install-smoke` |
| Backup → destroy → restore drill, `av admin backup` | `dr-drill` |
| Old-binary-vs-new-schema rolling-upgrade drill, self-calibrating (see `scripts/compat_drill.sh`) | `compat-drill` |
| Deprecation registry dry-run: prints every entry, what the next MAJOR would remove | `deprecation-dry-run` |

**`release.yml`** — tag push (`v*.*.*`) + `workflow_dispatch`:

| Surface | Job(s) |
|---|---|
| Release gate: stack-free suite, perf-history/BENCHMARKS freshness, CHANGELOG/VERSIONING sync, every required check green | `gate` |
| Wheels, cp310–cp314 × 3 OS via cibuildwheel | `build-wheels` matrix |
| sdist | `build-sdist` |
| `aether-vault` (AV Main) sdist + wheel | `build-meta` |
| Real install verification of the artifacts about to publish, 3 OS | `verify-install` matrix |
| AV Main install on the Lite wheel + the 1.13 upgrade procedure and repair (`scripts/upgrade_drill.sh`) | `verify-main-and-upgrade` |
| PyPI publish (OIDC trusted publishing) | `publish-pypi` |
| GitHub Release + release-gate report + SBOM + provenance attestation attached | `github-release` |
| Desktop installers (Windows, macOS universal, Linux) + `latest.json` attached to the release | `build-desktop` |
| Wiki regenerated from the repo and pushed (skipped without `WIKI_TOKEN`) | `publish-wiki` |
| Engine image: scan-before-push gate, multi-arch (linux/amd64+arm64), SBOM+provenance | `build-and-push-docker` |
| Rollback drill: previous image ↔ this release, data-survival proof | `rollback-drill` |

**`docker-edge.yml`** — push:master, path-filtered:

| Surface | Job(s) |
|---|---|
| `:edge` image: scan-before-push gate, SBOM+provenance | `build-and-push-edge` |
| Staging smoke: just-pushed `:edge` image, by digest, via `scripts/release_smoke.sh` | `staging-smoke` |

**`benchmarks.yml`** — schedule (weekly) + `workflow_dispatch` only (same posture as
`nightly.yml` — never produces a check-run for a specific commit, excluded from the
release gate for the same reason):

| Surface | Job(s) |
|---|---|
| Cross-tool benchmark capture (Git LFS/DVC/MLflow) against a live bare-metal registry stack, warm + `--no-daemon` cold; uploads `development/BENCHMARKS{,-cold}.md` + JSON snapshots as artifacts, never commits | `capture` |
| Fails when a row is >15% slower than the base commit in both base/candidate pairs captured on the same runner (`scripts/bench_gate.py`); runs apart from `capture` so a failing gate still lets `propose` open the PR | `gate` |
| Opens a review pull request (`bench/update-<run>`) with the captured tables; never merges, never touches the default branch | `propose` |

V1.6.1: added so the nine `av benchmark` rows still get run somewhere real on a schedule,
independent of whether the maintainer's own dev box has enough free RAM (+ Docker up) at
any given moment — see `todo.md`'s "Blocked by environment" history for why this needed
solving. Re-capturing `development/BENCHMARKS.md` for a real release is still a manual
step (download the artifact, review, commit) — this workflow only ever produces the raw
numbers.

Known residuals (deliberate): no Docker-daemon-dependent `av update --docker` flow test.
Dependabot has been removed (config deleted, all open PRs closed); dependency freshness
review is manual now.

## Database Migrations

The schema is owned by Alembic (`python/av_server/migrations/`); `create_all` is gone. Server startup runs the chain programmatically (`python/av_server/database.py::init_db`) — no alembic.ini, no manual step:

1. Fresh database → the full migration chain (`python/av_server/migrations/versions/`) creates every table exactly as `models/` defines them, then records the head in `alembic_version`.
2. Unrecorded schema (a pre-Alembic create_all volume, or any database whose version rows were lost while the tables stayed) → startup creates any MISSING model tables, heals known column drift in place (`_LEGACY_COLUMNS`) and stamps the chain applied. Zero-touch; only future revisions ever execute on it. Replaying into existing tables would crash startup with DuplicateTableError — that's what adoption detection exists to prevent (see [Probleme.md](Probleme.md) #70/#73).

Authoring a new migration:

```sql
-- 1. change python/av_server/models/
-- 2. generate + review:
--    alembic revision --autogenerate -m "add X"   (run from a checkout with DATABASE_URL set)
-- 3. restart the server — init_db() upgrades to head on boot
```

**Caution:** never edit an already-applied migration in place; append a new revision instead. A very old volume may still carry a `trees_object_hash_fkey`-style constraint predating the current FK-free schema — drop it manually once if inserts fail (documented in [CHANGELOG.md](CHANGELOG.md)).

**Invariant:** `_apply_schema` MUST run the chain inside `engine.begin()` (committing), never `engine.connect()`. Postgres DDL is transactional — a plain connect() rolls the entire freshly-built schema back at context exit while startup logs stay green (Probleme.md #70, four CI cycles undetected). SQLite can't catch regressions here: its driver auto-commits DDL.

**The 5-places checklist:** every new migration that adds a column to an EXISTING
table touches five files, not just the migration itself — a subset missed here has
surfaced on a legacy-volume-adoption path before (see `development/Probleme.md`):

1. `python/av_server/models/` — the ORM model, the real source of truth.
2. `python/av_server/database.py::_LEGACY_COLUMNS` — the same column, so a pre-Alembic or
   adoption-healed volume gets it too (`_heal_legacy_columns`).
3. `tests/test_migrations.py::test_migration_chain_resolves_to_single_head` — the
   `heads == [...]` and `walked == [...]` literal lists (new revision id appended).
4. `tests/test_migrations.py::test_chain_renders_downgrade_ddl_offline_for_every_revision`
   — the head-to-base order list.
5. `tests/test_migrations.py`'s per-revision downgrade-DDL expectations dict (search for
   the previous revision's own entry for the exact shape).

`scripts/e2e_scenario.sh` Phase C's legacy-volume-heal assertion resolves the expected
head from `ScriptDirectory` at runtime rather than a hardcoded literal, so it can't go
stale — nothing to add there for a new migration.

A NEW TABLE (rather than a new column on an existing one) needs none of items 2/5 — a
legacy volume simply lacks the whole table, which `_create_missing_tables()` already
handles from `Base.metadata` directly; only items 1/3/4 apply. See also the parallel
"exit code — six places" checklist in `docs/agents/for-agents.md` for a structurally identical
class of cross-file drift, mechanically checked by `tests/test_contract_matrix.py`.

## Inspecting PostgreSQL

Drop into psql inside the db container:

```bash
docker exec -it aether-vault-db psql -U av_user -d aether_vault
```

Useful reads — newest commits with their project attribution, and total CAS object count:

```sql
SELECT hash, message, project_id FROM commits ORDER BY timestamp DESC LIMIT 10;
SELECT count(*) FROM objects;
```

Tree structure hides in two places: `trees` rows carry per-layer and per-chunk manifests in JSON columns (`layers`, `chunks`), and merge commits split parents across `parent_hash` plus the `extra_parents` JSON column — see the Merge Contract in [architecture.md](architecture.md).

**Caution:** `TRUNCATE objects;` orphans every pushed tree silently — refs keep pointing at hashes whose shards may be gone. To reset the registry, tear down the whole stack with its volumes instead (`docker compose down -v`), which drops trees, refs, and objects together.

## Connecting Between Containers

Inside the compose network, services reach each other by service name:

- `db:5432` — Postgres (this exact hostname appears in `DATABASE_URL`)
- `redis://redis:6379/0` — RedisBloom cache
- `http://aether-vault-engine:8000` — registry API inside the compose network (the webui builds against `http://localhost:8000` for browser-side calls instead, and both subservices share the engine container anyway)

From the host machine, everything rides localhost — but two of these exist only because the dev compose maps them:

- `localhost:5432` — Postgres, DEV-ONLY mapping for the host-side test suite
- `localhost:6379` — Redis, DEV-ONLY for the same reason
- `localhost:8000` — registry API (engine container)
- `localhost:3000` — webui (same engine container)

**Standing rule:** the release compose intentionally drops the 5432/6379 mappings. Anything that depends on them must declare itself dev-only, like `tests/test_server.py` does via its reachability skip.

## Garbage Collection

GC is manual by design — trigger it when orphaned storage matters:

```bash
av gc        # POST /api/admin/gc under the hood
```

Mark-and-sweep deletes objects that no commit's Merkle tree and no record references, respecting the one-hour grace period (`GC_GRACE_SECONDS`) that protects uploads still racing toward their commit row. Run it after large force-branch deletions, aborted pushes, or whenever the Storage tab's object count drifts from what live history justifies. GC also rebuilds the RedisBloom filter from surviving hashes, so stale positive readings clear in the same pass.

## Workstation profile (v1.8.0)

`av hardware show` classifies the machine and recommends a profile; `av hardware profile --set
workstation|default|lowmem` stores it in `~/.aether-vault/config.json` (or set `AV_PROFILE`). A
profile is the lowest-precedence default for `threads`, `native_threads_max`, `python_pool_max`,
`stage_workers_max`, `stage_buffer_mb`, `test_workers` and `device`. `workstation` targets 16
cores / 32 threads and 32 GB: native pool up to 32, stage buffer 128 MB, `av test --workers auto`
(pytest-xdist, min of physical cores and RAM/2 GB), `--device auto`.

| Variable | Default | Effect |
|---|---|---|
| `AV_PROFILE` | unset | Overrides the stored profile for this process. |
| `AV_NATIVE_THREADS_MAX` | 16 | Cap on the native hashing pool (a profile may raise it). |

`docker/workstation.env.example` is a compose `.env` preset for the same machine (Postgres
buffers, Redis limit, uvicorn workers, DB pool). With Docker Desktop on WSL2, `memory=16GB` in
`.wslconfig` leaves room for it. Optional pip extras: `sci`, `aero`, `physics`, `math`, `quant`.

## Pinned CI installs and repository settings (v1.9.1)

- **Hashed lock files:** every workflow installs from `requirements/ci/*.txt` with `pip install --require-hashes`, then `pip install --no-deps --no-build-isolation -e .`. `python scripts/compile_requirements.py` regenerates them with `uv` (`--check` fails when `pyproject.toml` drifted); a profile's header records the digest of its sources.
- **Images and installers:** `Dockerfile` and `webui/Dockerfile` pin base images by digest (Dependabot's `docker` ecosystem bumps them), and the engine copies the Node binary from a pinned Node image instead of piping a setup script to a shell. `.devcontainer/post-create.sh` verifies the elan installer's SHA-256.
- **Repository settings:** `python scripts/apply_repo_settings.py` (dry run by default, `--apply` to write) creates the `master-safety` and `master-checks` rulesets from `.github/required-checks.txt`, turns on private vulnerability reporting and security updates, and leaves direct pushes to `master` working through an admin bypass.
- **Release attestations:** the release job attaches `aether-vault-<tag>.intoto.jsonl` and verifies every wheel and sdist; `python scripts/backfill_attestations.py` (dry run by default) does the same for earlier releases.
- **Best Practices:** `python scripts/best_practices.py --write` regenerates `.bestpractices.json` and `docs/operations/best-practices.md`; `python scripts/set_best_practices_badge.py <id>` adds the badge once the project is registered.

## Releases

Cutting a release is a tag push; everything else is pipeline:

1. Land work on `master` with green CI — see the CI Job Map above for the current, complete
   list of required jobs.
2. Curate highlights from [CHANGELOG.md](CHANGELOG.md) since the previous tag into release notes.
3. Tag and push:

```bash
git tag vX.Y.Z && git push origin vX.Y.Z
```

4. `release.yml` then builds wheels (cp310–cp314 × Windows/Linux/macOS via cibuildwheel) plus sdist.
5. PyPI publishes via trusted publishing (OIDC, environment `pypi`) — no stored tokens.
6. A GitHub Release appears with auto-generated notes and all artifacts attached.
7. GHCR receives `:latest` + the version tag of the one **engine image** (`aether-vault-engine`); there are no slim
   variants — see `VERSIONING.md`'s "Removed in v1.10.0: one Docker image".

Users pick releases up themselves:

```bash
av update                 # check PyPI, optionally upgrade
av update --docker        # pull latest image + restart the local backend
```

**Verified directly:** all pinned actions are the Node-24 majors (`checkout@v5`, `setup-python@v6`, `setup-node@v6`, `upload-artifact@v7`, `download-artifact@v7`) — bumped deliberately off Node-20 deprecation warnings; do not downgrade pins.

**Caution:** anyone adding a new uvicorn-starting CI job must export a writable `AV_DATA_DIR` explicitly — the `/data` default is volume-backed in containers only. The webui-e2e incident in [CHANGELOG.md](CHANGELOG.md) is the reference failure. Versioning semantics for what deserves MAJOR vs MINOR live in [`../VERSIONING.md`](../VERSIONING.md).

## CUDA Base Matrix (`av env replay --dockerfile --cuda TAG`)

`--cuda TAG` switches the generated Dockerfile's builder base from `python:slim` to
`nvidia/cuda:<TAG>-runtime-ubuntu22.04`. These are the tags this project has actually
built and smoke-tested a resulting image from (`av_areas/runs/command/env.py::_VALIDATED_CUDA_TAGS`)
— a tag outside this set still generates a Dockerfile (nvidia/cuda publishes far more
tags than any one project validates; this is a warning, never a hard failure), just with
no guarantee the combination builds cleanly:

| Tag | CUDA runtime | Notes |
|---|---|---|
| `12.1.0` | CUDA 12.1.0 | oldest validated — PyTorch 2.1–2.3 era |
| `12.1.1` | CUDA 12.1.1 | patch bump of the above |
| `12.4.1` | CUDA 12.4.1 | PyTorch 2.3–2.5 era |
| `12.6.2` | CUDA 12.6.2 | PyTorch 2.5+ era |
| `12.8.0` | CUDA 12.8.0 | current, Blackwell-generation driver baseline |

Update `_VALIDATED_CUDA_TAGS` (and this table) after actually building and smoke-testing
a new tag — this list is a validation record, not an aspirational target.

## Local Development Without Docker

Install from source — this compiles the C++ core via pybind11, so build tools + CMake are required:

```bash
pip install -e .[dev]
```

Most of the suite runs stack-free — CLI behaviors, core bindings, sync against the fake registry, merge algorithms:

```bash
pytest tests/test_cli.py tests/test_core.py tests/test_sync.py tests/test_merge.py
```

Running the server bare-metal works, with the one non-negotiable env var:

```bash
AV_DATA_DIR=$(mktemp -d) DATABASE_URL=postgresql+asyncpg://... REDIS_URL=redis://...
python -m uvicorn av_server.server:app --host 0.0.0.0 --port 8000
```

**Caution:** full server/E2E coverage needs the compose stack. Bare-metal uvicorn against disposable local Postgres approximates it, but the real-wire tests, two-repo E2E flows, and Playwright suites all assume the dockerized topology — treat stack-free runs as a fast inner loop, not a substitute.

## Editions (v1.14.0)

- `AV_CLIENT_EDITION` (`lite|main|auto`): overrides the installed edition, for tests and CI. Not the server's `AV_EDITION`.
