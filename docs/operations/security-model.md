# Security model

A summary of `development/threat-model.md`, which holds the full analysis.

- **Authentication.** Optional access-token gate; DB-backed tokens with scopes; per-user tokens; SSO (OIDC, SAML) and SCIM provisioning.
- **Authorization.** Role-to-scope resolution, scope checks and tenancy checks are pure functions (`av_server/authz.py`), specified in Lean:
  a decision never exceeds the role, never leaves the scope, anonymous principals never write, and a custom role never exceeds its creator.
- **Tenancy.** `AV_TENANCY_ENFORCE=1` makes a valid credential that does not own the target project fail with `tenant_denied` (22).
- **Integrity.** Objects are content-addressed and verified; commits can be signed (ed25519); the audit log is hash-chained and optionally
  signed. Truncating a chain's tail is not detectable from an export alone (proved in `AuditChain.lean`), so record the head hash elsewhere and check
  it with `av audit verify --export FILE --expect-last-hash HASH`.
- **Secrets.** SSO provider secrets are masked in every API response; the mask is idempotent and never reveals a prefix.
- **Rate limiting.** Fixed-window per client and bucket class; the destructive GC endpoint is limited by default.
- **Supply chain.** Actions pinned by commit, Scorecard, CodeQL, dependency audit, SBOM and provenance attestations on release images.

Report a vulnerability as described in [Security](../about/security.md).

## Accounts, payments and support access (v1.11.0)

- Passwords and the owner key are stored as scrypt hashes, tokens as hashes; two-step codes are required for staff in the cloud.
- A plan changes only after a signed payment event; no card data reaches this software.
- Support can read a customer's content only with that customer's time-limited permission, read-only and logged.
- The PIN lock protects against casual use, not against someone who copies your files.

The full list of threats is in `development/threat-model.md` in the repository.

## AV Driver

The Driver serves only verified bytes, over an authenticated loopback channel, with rights per repository. Its agent rules do not
stop a program of the same operating system user. See [Driver security](../driver/security.md).

## Migration and plugins (v1.16.0)

A source is untrusted data: paths, sizes, counts and nesting are limited, nothing from it is executed or unpickled, and files are
searched for passwords and keys before they are committed. Plugins from others run in their own process with an empty
environment and only the connections they declared; that limits mistakes and leaks but is not a full sandbox against hostile code
running as the same user. See [plugin security](../integrations/plugin-security.md) and [privacy](../integrations/privacy.md).
