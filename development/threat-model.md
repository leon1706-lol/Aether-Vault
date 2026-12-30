# Threat model

Living doc — a threat→mitigation→residual-risk record for the registry, tokens,
webhooks, and signing keys, plus an annual review cadence. `SECURITY.md` is the reporting
process and the plain-language trust statements for operators; this document is the
systematic threat model those statements are drawn from. Update this file (not just
SECURITY.md) whenever a mitigation changes, and log the annual pass at the bottom.

## Assets

| Asset | Where it lives | Why it matters |
|---|---|---|
| Repository history (commits, trees, refs) | Postgres (`commits`, `trees`, `refs`) + CAS object store | The versioned artifact/dataset/code record itself — the product's core data |
| CAS object bytes | Filesystem shards under `AV_DATA_DIR/objects/` | Model weights, datasets, code — potentially large, sensitive, or proprietary |
| `AV_API_TOKEN` / per-user tokens | `.env` next to the compose file (plaintext) | Bearer credentials for Protected-mode registries |
| Webhook signing secrets | `webhooks.secret` column (plaintext) | HMAC key subscribers trust to authenticate delivery bodies |
| Commit signing private keys | `.av/keys/signing.pem` (0600), archived copies under `.av/keys/archive/` | Proves payload integrity for signed commits |
| Audit log | `audit_log` table | Who-did-what-with-what-outcome — itself a security-relevant record |
| Run/metrics metadata | `runs`, `run_commits` tables | Experiment provenance; not usually sensitive alone, but reveals project shape |
| DB-backed API tokens / sessions | `api_tokens.token_hash`, `sessions.token_hash`/`refresh_hash` (sha256, never the raw token) | The enterprise-path credential store — independent of `.env`, remotely administrable (`av token`) |
| The tenant boundary itself | `tenant_id` column + Postgres RLS policy on 28 tables, enforced when `AV_TENANCY_ENFORCE=1` | What separates one customer's data from another's on a shared registry — the asset a multi-tenant deployment's entire trust model rests on |
| Backup artifacts | `db.dump` + `objects.tar.gz` written by `av admin backup create`, wherever the operator points `OUTPUT_DIR` | A full, UNENCRYPTED copy of the database and every CAS object — as sensitive as the live system, and easier to accidentally leave somewhere less protected (a laptop, an unencrypted bucket) |
| The `av_app` non-superuser DB role's credential | A fixed literal in `docker-compose.yml` (matching the existing `av_password` posture for `av_user`) | The identity RLS actually enforces against — see T15 below |
| SSO provider client secrets | `sso_providers.config`, Fernet-encrypted at rest under `AV_SECRET_KEY` (`sso_crypto.py`) | The credential this server uses to authenticate itself to an external IdP during OIDC code exchange — compromise lets an attacker impersonate this server to the IdP |
| The IdP trust relationship itself | Implicit — whichever OIDC/SAML provider an admin registers via `av idp add` is trusted to assert user identity and group membership | Everything downstream (JIT-provisioned accounts, group→role mapping) inherits whatever the IdP asserts; a compromised or misconfigured IdP is a direct path to this server's own access control |
| SCIM provisioning tokens | An `api_tokens` row carrying the `scim` scope, same storage/hashing as any other token | Holds full create/update/deprovision power over every user and group in its tenant — a materially broader blast radius than a typical read/write token |

## Actors

- **Anonymous client** — any process that can reach the registry's HTTP port with no
  credentials (default "Anonymous" mode, or any exempt route in Protected mode).
- **Authenticated user** — holds a valid owner shared secret or per-user token.
- **Registry operator** — controls the host running Postgres/Redis/the engine container;
  has filesystem access to `AV_DATA_DIR`, `.env`, and the database.
- **Repo-local attacker** — has write access to a checkout's `.av/` directory (e.g., a
  compromised dependency running as the same OS user) but not necessarily registry
  credentials.
- **Webhook subscriber** — an external HTTP endpoint the operator configured to receive
  signed event deliveries.
- **Passive network observer** — can see traffic between client and registry (relevant
  only where TLS termination is the operator's own responsibility — see SECURITY.md's
  "put TLS termination in front of uvicorn" recommendation).
- **Tenant admin** — holds the `admin` permission via a role binding SCOPED to
  one tenant (or one project within it) — distinct from a registry operator, who has
  infrastructure-level access regardless of any tenant boundary.
- **Cross-tenant attacker** — an authenticated identity belonging to tenant B,
  attempting to read or write tenant A's projects/commits/runs on the same shared
  registry. The actor the tenancy guard + RLS backstop (T14) exist specifically for.
- **Backup operator** — whoever runs `av admin backup create/restore`; needs
  either direct Postgres client-tool access or `docker exec` rights into the DB/engine
  containers, and ends up holding a full, unencrypted copy of the database and CAS tree
  on their own machine.
- **Identity provider** — the external OIDC/SAML system an admin registers via
  `av idp add`; trusted to assert user identity, email, display name, and group
  membership. Not controlled by this codebase — a trust boundary distinct from every
  other actor here, none of which requires trusting a third-party system's own assertions.
- **SCIM provisioner** — an external system (an IdP's SCIM connector) holding a
  `scim`-scoped token, driving `/scim/v2/*` to create/update/deprovision users and groups
  in one tenant. Distinct from a tenant admin: it acts through a fixed protocol surface,
  not the general admin API, but with materially broad power within that surface.

## Trust boundaries

```
CLI/SDK/plugin  --HTTP(S)-->  registry (FastAPI)  <-->  Postgres
      |                            |    \
      |                        (auth        \--> Redis (bloom filter, perf-only)
      |                         middleware)
      |                            |
      +-- reads/writes .av/ -------+
      |   (local trust boundary:                     registry  --HTTP(S)-->  webhook subscriber
      |    OS-user filesystem                                  (signed, HMAC-SHA256)
      |    permissions)
      v
  local disk (.av/keys/, .env, pending_push)
```

Every arrow crossing a box is a place credentials or payloads can be intercepted, forged,
or replayed if the mitigation on that edge fails.

## Threats, mitigations, residual risk

| # | Threat | Mitigation | Residual risk |
|---|---|---|---|
| T1 | Unauthenticated read/write against an Anonymous-mode registry exposed to an untrusted network | Documented as the deployment default only for trusted networks; `av auth set-token` switches to Protected mode, gating every route except `/api/health`, `/api/ready`, `/docs`, `/openapi.json`, `/redoc` | **Accepted by design** — a deployment that deliberately runs Anonymous mode on an untrusted network is a configuration choice, surfaced by `av init` and SECURITY.md |
| T2 | Token theft from `.env` (plaintext on disk) | File lives outside version control (`.dockerignore`/`.gitignore`); `av auth rotate` invalidates a leaked token immediately; per-user tokens (`av auth add-user`) limit blast radius to one identity, individually revocable. **Now:** `av secrets seal` encrypts the deployment `.env` into `.env.sealed` under `$AV_SECRETS_KEY` (`unseal` feeds a start-up pipe); `av doctor` warns while a plaintext `.env` still holds secrets | Mitigated — the plaintext file can be removed (`--remove-plain`); the key itself must live outside the host (secret manager / operator shell), which is the operator's boundary |
| T3 | Token replay / brute force | `secrets.compare_digest` (timing-safe compare) on every candidate; tokens are `secrets.token_urlsafe(32)` (256 bits of entropy) — brute force is computationally infeasible. **Now:** Failed authentication is rate-limited per client (`AV_AUTH_RATE_LIMIT`, default 20/min; 429 + `Retry-After`) — valid tokens are never throttled, so a flood cannot lock the owner out | Mitigated — a distributed attacker is bounded per source address; 256-bit tokens remain infeasible to guess |
| T4 | Expired-but-leaked per-user token still works | Optional `--expires-in-days` on `av auth add-user`; `_resolve_identity()` rejects an expired token server-side even if the raw string is still known. **Now:** New user tokens expire after 90 days by default (`AV_TOKEN_DEFAULT_TTL_DAYS`); `--no-expiry` is the explicit, audited opt-out | Mitigated — only the owner's shared `AV_API_TOKEN` and tokens created with `--no-expiry` stay valid until revoked; rotate with `av auth rotate` |
| T5 | Ref race / concurrent-write corruption from two agents | Compare-and-swap (`expected_hash`) unconditional on every ref push; a losing race queues via `.av/pending_push` rather than silently overwriting or losing a commit | **Accepted by design** — compare-and-swap is the guarantee; a losing writer retries safely |
| T6 | Hostile/oversized push payload (resource exhaustion) | Server-side caps: 100,000 tree entries, 1,000 metrics, 200 tags, 20,000-char message, 200-char tag length; ref names pass a strict regex rejecting path-traversal (`..`) before touching the filesystem fallback. **Now:** The caps are the defaults and operator-tunable inside hard ceilings (`AV_MAX_TREE_ENTRIES`, `AV_MAX_METRICS`, `AV_MAX_TAGS`, `AV_MAX_MESSAGE_CHARS`; a value above the ceiling is clamped) | Mitigated — a deployment can tighten or loosen the limits, but never past the ceiling |
| T7 | Object-hash spoofing (claiming a hash for different bytes) | Every upload is re-verified server-side against its claimed SHA-256 before acceptance; `hash_file` is the canonical hasher shared by client and the verification path | **Accepted by design** — SHA-256 collisions are not a practical threat |
| T8 | Webhook secret exposure via registry compromise | Secrets are masked in every list/read API response (only the last few characters shown); full value only ever transmitted once at creation. **Now:** Webhook signing secrets are Fernet-encrypted at rest under `AV_SECRET_KEY` (migration `0019` encrypts existing rows) and decrypted only at signing time; list responses show `***` | Mitigated — a database dump alone no longer yields the secrets; an attacker who also holds `AV_SECRET_KEY` (or the running process) can still sign deliveries, which is inherent to signing server-side |
| T9 | Forged webhook delivery (a subscriber accepting a spoofed event) | `X-AV-Signature: hex(hmac-sha256(secret, body))` on every delivery; the canonical signed body is reconstructed byte-identically on retry so a replay-detection subscriber can also check `X-AV-Event-Id` for duplicates | **Accepted by design** — verifying the signature is the subscriber's job; the registry cannot enforce it |
| T10 | Signing-key theft enabling forged "signed" commits | Private key file permissions 0600; rotation archives (never deletes) old keys so history keeps verifying; SECURITY.md states plainly "anyone who can write to `.av/keys/` can sign as you" | **Accepted by design** — signing is tamper evidence over a local-filesystem trust boundary, not a PKI; verify keys out of band |
| T11 | Audit log tampering/deletion by a privileged attacker | `av audit prune` is admin-scoped (same auth as every other admin route) and supports `--dry-run` so an operator can review before an irreversible delete; every mutating route is enforced-covered by `tests/test_audit_coverage.py`'s CI matrix. Every row is hash-chained (`chain_hash`, migration `0016`) — tampering or deleting a row breaks `av audit verify`'s chain check from that point forward, and optional ed25519 signing (`AV_AUDIT_SIGNING_KEY_PATH`) adds non-repudiation. **Now:** `av audit anchor FILE` appends the chain head to an append-only file kept off the database host; `av audit verify --anchors FILE` flags any anchored row that was rewritten or deleted | Mitigated — rewrites before the newest anchor are detected; rows added after it are covered by the next anchor, so anchor on a schedule |
| T12 | Path traversal via a crafted ref name reaching the filesystem CAS fallback | `validate_ref_name()` rejects traversal-shaped names before any filesystem path is built; `CASStorage._safe_ref_path()` additionally resolves and checks the result stays under `refs_dir` (defense in depth — two independent checks, not just one) | **Accepted by design** — two independent checks (ref-name validation and resolved-path containment) leave no known gap |
| T13 | Registry export/restore archive tampering | Every object is hash-re-verified on both export (download) and restore (before upload) — a corrupted or tampered archive shard is rejected rather than silently re-ingested. **Now:** `registry export` signs `manifest.json` with the operator's ed25519 key (`manifest.sig`); `registry restore` refuses an unsigned or altered manifest unless `--allow-unsigned`, and `--trusted-key` pins the signer | Mitigated — substituting the manifest or a shard is detected; an archive exported with no signing key is unsigned and restores only with the explicit flag |
| T14 | Cross-tenant data access via a route that forgets its own tenant guard | Two independent layers: an application-level guard (`_enforce_project_tenant`, a GLOBAL FastAPI dependency — every route gets it by construction, not opt-in per route) AND Postgres row-level security enforced by the non-superuser `av_app` role (migration `0015`) as a genuine backstop, live-verified via a raw SQL probe with the application layer entirely bypassed. Both gated behind `AV_TENANCY_ENFORCE` (off by default) | **Accepted by design** — RLS bypass is a software boundary for the two cross-tenant workers and per-tenant CAS isolation is a schema prerequisite only; both are documented design limits |
| T15 | `av_app`/`av_user` DB credential exposure | Same posture this repo already accepts for `av_password` (a fixed literal in `docker-compose.yml`, this repo's own reference dev topology) — `av_app` is additionally the LOW-PRIVILEGE role (no DDL, no superuser, no BYPASSRLS), so its compromise alone cannot escalate to schema changes or an RLS bypass the way `av_user`'s always could | **Accepted by design** — production deployments rotate the placeholder database passwords like any other credential |
| T16 | Backup artifact theft | `av admin backup create` requires an explicit, operator-chosen `OUTPUT_DIR` — never a predictable or auto-selected location. **Now:** `av admin backup create --encrypt` (default when `$AV_BACKUP_PASSPHRASE` is set) seals the dump and objects with scrypt + AES-256-GCM; the manifest is signed and `restore` verifies checksum and signature first | Mitigated — a stolen backup directory is ciphertext; the passphrase is the operator's to store separately |
| T17 | Stale DB-backed token/session after revocation | `identity.py`'s principal-resolution TTL cache (`AV_AUTH_CACHE_TTL_SECS`, default 30s) trades a small, bounded revocation-latency window for avoiding a DB round trip on every single request. **Now:** A revocation also publishes on the Redis `av:token-revoked` channel and every replica evicts the cached principal at once; the TTL cache stays as the fallback if Redis is down | Mitigated — with Redis reachable revocation is immediate across replicas; if it is down, the old bounded window (`AV_AUTH_CACHE_TTL_SECS`) applies |
| T18 | `av admin backup restore` targeting the wrong database | No auto-detection of "the local docker stack" (unlike `av auth`) — every invocation requires an explicit `--database-url`/`--db-container`, and `restore` additionally refuses a non-empty target without `--force`. This design choice exists because an auto-detecting mutating command silently hitting the wrong stack is a real incident class — see `development/CHANGELOG.md` Phase 60 | **Accepted by design** — an operator who passes the wrong URL and `--force` has overridden the tool's one safety check |
| T19 | A compromised or malicious IdP asserting false identity/group claims | ID-token/assertion signature is verified against the IdP's own live JWKS (OIDC) or via `pysaml2`'s signature/condition checks (SAML) — this server only trusts claims from a key the IdP itself controls, not an unauthenticated bearer of a token shape. Group→role mapping is scoped to whatever `group_role_map` an admin explicitly configured — an unmapped group name asserted by the IdP grants nothing | **Accepted by design** — a registered IdP is trusted for the claims it signs, as in every SSO integration |
| T20 | OIDC/SAML replay — a captured callback code, ID token, or SAML assertion reused by an attacker | OIDC: PKCE (code_verifier never leaves this server, so a captured `code` alone is unusable) plus nonce-replay checking on the ID token. SAML: a Redis-backed assertion-ID dedup (atomic `SET NX`) rejects a second POST of the identical assertion outright | **Accepted by design** — Redis-TTL replay windows are bounded by minutes and PKCE closes the code-interception case; standard for both protocols |
| T21 | JIT provisioning creating or hijacking an account via a spoofed/reused email claim | JIT is OFF by default per provider — an admin must explicitly opt in (`av idp add --jit`). When on, `upsert_user_from_claims` links by `(provider_id, subject)` first, falling back to email match only for a genuinely new identity — an existing `user_identities` link always wins, so a later claim with the same email cannot silently re-target an already-linked account to a different IdP subject. **Now:** An IdP email counts only when the IdP marks it verified (OIDC `email_verified`, SAML `trust_email` / `email_verified_attribute`); linking a new identity to an existing local account by email is refused unless `AV_SSO_LINK_BY_EMAIL=1` | Mitigated — an unverified or attacker-chosen email can neither create an account carrying that address nor take over an existing one |
| T22 | SCIM token compromise | Same storage/hashing as every other `api_tokens` row (sha256, never plaintext, immediately revocable via `av scim token revoke`/`av token revoke`) — no special exemption from existing token hygiene | **Accepted by design** — a `scim` token's reach is broad by design and `av scim token create` says so |
| T23 | Someone copies the account files and guesses the PIN | Tokens are AES-GCM encrypted; in "always ask" mode the key needs PIN and device key file; five wrong tries delay, ten delete the token | **Accepted by design** — 10,000 PINs cannot resist an offline copy; documented for users |
| T24 | The owner key leaks | Random 24 characters (own key at least 8), only its scrypt hash on the server, written only to the owner's Desktop; a new device needs an emailed code, cloud also two-step; 5 tries then 15 minutes; `av owner reset-key` ends the old key and all admin sessions | Mitigated — a stolen key **and** the owner's mailbox or a known device is still full control |
| T25 | Forged, replayed or reordered payment events | Signature and timestamp checked on the raw body; event ids stored once; older events ignored; the plan changes only from a webhook, never from the return page | Mitigated — never exercised against a real provider |
| T26 | One trial taken many times | One per verified account and per keyed machine-id or MAC hash, deleted after 24 months | **Accepted** — a new mail address on a new virtual machine gets another trial |
| T27 | Support or staff reading customer content | Developers see masked emails; content needs a time-limited permission from the customer, is read-only, logged and visible to them | Mitigated — whoever runs the server and database can read anything |
| T28 | Server-side requests to internal addresses (webhooks, OIDC, own storage) | `netguard` resolves, refuses private, loopback, link-local and metadata addresses, connects to the checked address, follows no redirect | Mitigated for webhooks and OIDC in cloud (self-hosted only with `AV_BLOCK_PRIVATE_URLS=1`). **Residual:** an own-storage endpoint is checked when it is connected; the S3/Azure libraries resolve it again later, so a customer who controls its DNS could repoint it. Restrict the engine's outbound network before selling own storage |
| T29 | A repository that ships a crafted `status` cache to print terminal text | The launcher's records live in the user's runtime folder, never in the repository | Mitigated |
| T30 | A forged license key | ed25519 signature, offline check, one-year maximum, optional device binding; revocation reaches online servers only | Mitigated — a leaked signing key needs a new key pair and a release |
| T31 | Text in commits steering `av ask` | It is read-only, sends no weights or datasets, treats stored text as data and checks that every cited commit exists | **Accepted** — the answer itself can still be wrong or slanted |
| T32 | Someone on the network poses as a paired computer or listens in (AV Driver peers) | TLS 1.3 with both certificates pinned; pairing needs a one-time secret that expires in ten minutes and names the certificate; private addresses only; off by default; paused on public Windows networks | Mitigated |
| T33 | A faulty or hostile neighbour sends wrong or endless bytes | Every piece is checked against its digest before anything reads it, messages and bodies are bounded, two failures rest the neighbour | Mitigated — a neighbour can only be slow |
| T34 | A paired computer asks for more than was shared | Only objects in the commits of a shared project are answered; "not allowed" and "not here" are the same answer; revoking takes effect on the next connection | Mitigated — whoever is paired can read everything in a shared project's history |
| T35 | A compromised cluster node uses the credential a neighbour's workload showed it | The credential is read-only, one project, at most 15 minutes, and travels only between node plugins over the cluster authority's TLS; a NetworkPolicy keeps others out | **Accepted** — node plugins already run privileged and are trusted equally; leave `peers.enabled` off if not |
| T36 | A node of a cache fabric asks another for data it may not read, or hands it forged bytes | Nodes are certified by the group's authority (mutual TLS) and revocable; a node serves only with a grant signed for one project and commit, at most 15 minutes old, for an object that commit holds; copies are kept only with such a grant and the right digest | Mitigated — a certified node can read what it is granted |
| T37 | The group's authority keys are stolen (owner's disk or registry database) | Owner: files readable only by the user; registry: encrypted with `AV_SECRET_KEY`, row-level security, admin-only joining, audit entries | **Accepted** — without `AV_SECRET_KEY` the registry stores them as it stores other secrets, in clear |
| T38 | A data source (or whoever controls its listing) names files to escape the mount folder, or points it at internal services | Every listed name passes the same path rules as a tree; redirects are never followed; internal addresses are refused unless `--allow-private`; a hostile address that changes between the check and the connection is not covered (the client libraries resolve again) |
| T39 | Source credentials leak through the Driver | They travel only over the authenticated local channel and stay in memory; mount records, receipts and logs hold the address without its query; they are never sent over plain HTTP to another computer |
| T40 | A source changes a file under a mount, or a second writer overwrites one | Reads ask for exactly the listed version and fail otherwise; the first full download's SHA-256 is kept; uploads and deletions are conditional where the service supports it, a losing write is saved under a conflict name (a plain folder is checked just before the rename, not atomically) |
| T41 | Another user of the machine, or a program on the network, talks to the Driver runtime | A user-only Unix socket (0600 in a 0700 folder, peer user id checked) or a named pipe whose access list holds that user alone and refuses remote clients; no network port; every request and answer signed, nonces accepted once | Programs of the same user can read the secret and are trusted as that user; agent rules limit what agents ask, not what such a program can read from a mounted folder |
| T45 | A malicious migration source (hostile paths, archives, metadata, endless answers) | Nothing from a source is executed or unpickled; path, size, depth and ratio limits (`core/limits.py`); unexpected shapes end as `Damaged`; private addresses are refused unless allowed | Mitigated; the limits bound resources, they do not make untrusted data trustworthy |
| T46 | A malicious plugin | Owner approval, signed index with expiry and serial, file hashes, wheels only, own process with an empty environment, declared permissions and addresses, blocking | **Accepted** — not a sandbox against code running as the same user; framework plugins run inside training code |
| T47 | The store signing key is stolen | The key is a repository secret with an offline copy; clients refuse older indexes; a new key ships with an AV release | **Accepted** until that release; an attacker could publish an index in the meantime |
| T48 | The submission workflow is used to run code with the repository's rights | The form is read as data; the job that runs plugin code has no permission or secret; a separate job posts results | Mitigated |
| T49 | Secrets or personal data travel into a repository with a migration | Scan of every revision, a pause by default, originals deleted, values never in logs or reports | **Accepted** — a scan cannot find everything |

## Out of scope (see SECURITY.md's own "Out of scope" section)

Social engineering, brute force against deployments this project doesn't operate,
vulnerabilities in Docker/Postgres/Redis themselves, and self-hosted misconfigurations
that expose ports publicly without Protected mode enabled.

## Annual review log

Review this document at least once a year (or after any change to auth, signing,
webhooks, or the registry's trust boundaries) — re-read every row above against the
current code, add new threats introduced by new features, and record the pass here:

| Date | Reviewer | Notes |
|---|---|---|
| 2026-09-02 | Claude Sonnet 5 (v1.3.0 depth pass) | Initial version of this document — threats T1–T13 derived from the current codebase (auth middleware, ref CAS, webhook signing, commit signing, audit coverage, registry export/restore) and cross-checked against SECURITY.md's existing plain-language statements for consistency. |
| 2026-09-05 | Claude Sonnet 5 (v1.3.2 enterprise-readiness pass) | Added T14–T18 for the new surfaces shipped this pass: hard multi-tenancy (app guard + RLS via the new non-superuser `av_app` role, migration `0015`), DB-backed tokens/sessions, and `av admin backup`. T11's "future mitigation" (signed/hash-chained audit logs) is still NOT built this pass — remains open. SSO/SCIM introduce no new threats here because they introduce no code here — zero lines shipped this pass. |
| 2026-09-05 | Claude Sonnet 5 (v1.3.3 SSO & SCIM pass) | T11 updated — audit-log hash-chaining/signing shipped this pass (a prior pass this same day), closing part of that gap; residual risk narrowed to "an attacker with direct DB write access can still rewrite the whole chain consistently" rather than "no tamper-evidence at all". Added three new assets (SSO provider client secrets, the IdP trust relationship itself, SCIM provisioning tokens), two new actors (identity provider, SCIM provisioner), and T19–T22 for SSO/SCIM's genuinely new attack surface: a compromised/malicious IdP asserting false claims, OIDC/SAML replay, JIT-provisioning account-hijack risk, and SCIM token compromise. All four residual risks are industry-standard for SSO/SCIM integrations generally, not specific implementation gaps — documented as such rather than overstated. |
| 2026-12-14 | Claude Sonnet 5.5 (v1.10.0 residual-risk pass) | Fixed T2, T3, T4, T6, T8, T11, T13, T16, T17 and T21 (each with tests); every other residual is now recorded as accepted by design with its reason. |
