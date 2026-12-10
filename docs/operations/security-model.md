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
