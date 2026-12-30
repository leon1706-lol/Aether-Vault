# Security Policy

Aether-Vault versions ML artifacts and runs a networked registry service — we take both
local-data-integrity and remote-attack-surface reports seriously.

See `development/threat-model.md` for the systematic threat→mitigation→residual-risk
record this file's statements are drawn from (assets, actors, trust boundaries, an
annual review log).

## Reporting a vulnerability

**Please do not report security issues in public GitHub Issues.**

Use GitHub's private vulnerability reporting:
[Open a private security advisory](https://github.com/leon1706-lol/Aether-Vault/security/advisories/new)
on this repository. This keeps the details confidential until a fix is ready.

Include what you can of: affected component (CLI / `av_server` / webui / packaging),
affected version (`av --version` or the tag), reproduction steps or PoC, and your assessment
of impact. You will get an acknowledgment within **72 hours** (always under 14 days), a status
update at least every 7 days while a fix is in progress, and public credit in the fix's release
notes (unless you prefer to stay anonymous).

**Fix timeline.** A confirmed vulnerability of medium or higher severity is fixed (or mitigated
with a published workaround) within **60 days** of the report; critical ones are prioritized
ahead of everything else. Every release that fixes a publicly known vulnerability says so, with
its CVE or advisory id, in the GitHub release notes and `development/CHANGELOG.md`; a release
without such a line fixed none. Dependency advisories are tracked by Dependabot and
`osv-scanner`, and unfixable ones are listed with a reason in `osv-scanner.toml`.

**Reporting a plugin.** A plugin from the Plugin Store that misbehaves is reported the same way, with its id and
version. It is answered, checked and, if confirmed, blocked in the signed index; installed copies are switched off at the
next check. The steps are in [`store/INCIDENTS.md`](store/INCIDENTS.md).

## Supported versions

Only the **latest tagged release line** receives security fixes:

| Version | Supported |
|---|---|
| latest `vX.Y.Z` on PyPI | ✅ |
| older tags | ❌ — upgrade via `pip install --upgrade aether-vault` |
| `master` HEAD | best effort (fixes land here first) |

Both packages, `aether-vault-lite` and `aether-vault`, share this policy and this table. A token is never sent over
plain `http` to a non-loopback host unless a remote is explicitly allowed to (`--allow-insecure-auth`).

## Scope guidance

**In scope:** anything that lets an unauthenticated/unauthorized party read, write, or
destroy repository data; path traversal in ref/hash handling; hash-verification bypasses;
unsafe deserialization; supply-chain issues in our published artifacts; credential leakage
in logs, config files, or the token handoff flow.

**Hardening status:** CORS is locked to the webui origin by default (`AV_CORS_ORIGINS` to
widen) and the destructive GC endpoint is rate-limited by default (`AV_RATE_LIMIT_GC`,
`10/minute`). Per-user access tokens
(`AV_AUTH_USERS` via `av auth add-user`) exist alongside the owner's shared
secret — each teammate revokes/rotates independently and commits attribute to their username.
DB-backed RBAC (roles/role-bindings, `av role`/`av token`/
`av user`/`av tenant`), hard multi-tenancy (an application-level guard plus Postgres
row-level security enforced via a dedicated non-superuser DB role — both gated behind
`AV_TENANCY_ENFORCE`, off by default), and `av admin backup`/`restore` for disaster
recovery are also available. Audit logs are cryptographically hash-chained
(`chain_hash` on every row, migration `0016`, `av audit verify` detects tampering from
the first broken row forward; optional ed25519 signing via `AV_AUDIT_SIGNING_KEY_PATH`
adds non-repudiation), SSO (OIDC authorization-code+PKCE and SAML 2.0, `av login`/`av
idp`), and SCIM 2.0 provisioning (`/scim/v2/*`, `av scim`). SSO/SCIM's protocol handling
is implemented and tested against this server's own routes. OIDC login, the device flow, a
wrong password, a replayed state, a wrong issuer, a rejected client secret and an unreachable
IdP are driven against a real Keycloak in CI (`live-idp`). Okta and Microsoft Entra ID tests run
when a tenant's secrets are configured (`live-idp-hosted`), and only their redirect and
refusal paths are automated; SAML and SCIM have not been driven against a live external IdP,
and nobody has exercised key rotation against one. See
`development/threat-model.md`'s T19–T22 for the genuinely new trust boundary an external
IdP introduces. Reports about the shipped defaults are still welcome — reference them so
we can link.

**Out of scope:** social engineering, brute-force against deployments you don't own,
vulnerabilities in Docker/Postgres/Redis themselves (report upstream), and self-hosted
misconfigurations that expose ports publicly without Protected mode enabled.

## Hardening recommendations for operators

Run registries with `av auth set-token` ("Protected" mode) and issue per-user tokens via
`av auth add-user` so teammates never share the owner secret and can be revoked
individually; keep Postgres/Redis off the host network (the release compose file already
omits their port mappings), keep the default CORS lock and GC rate limit in place (widen
`AV_CORS_ORIGINS` only for deployments that actually need it), and put TLS termination
in front of uvicorn for any non-localhost use.

Trust surfaces: the audit trail (audit_log, on by default, disable with
AV_AUDIT_LOG=0) records who performed each mutation; webhook signing secrets are stored
registry-side because deliveries must be signed — treat registry compromise as secret
compromise for subscribers; commit attestations are HMAC-based integrity-v0 (tamper
evidence vs. key-holders only). Asymmetric (ed25519) commit signing is a regular,
free-tier feature (`av registry keygen`) — see the next section.

## Accounts and selling

Report problems with sign-in, sessions, the PIN lock, the owner key, payments or license keys privately, as above. A 4-digit PIN is not
protection against someone who copies your files; see `development/threat-model.md` (T23-T31) for what is and is not covered.

## How `master` is protected

Every change reaches `master` through a pull request with all required checks green; the rules apply to administrators too
(no bypass), history stays linear, force pushes and deletions are blocked, and review conversations must be resolved.
Required approvals and code-owner review are **off** on purpose: this is a single-maintainer repository, and a required
second reviewer would need a second account. Scorecard's Branch-Protection finding for those two items is dismissed for that
reason; PR branches are deleted automatically after merge.

## Signed commits - the trust model, stated plainly

`av registry keygen` generates an ed25519 keypair under `.av/keys/` (private key 0600);
commits made afterward are signed automatically, and `av verify <hash>` validates the
signature over the canonical commit payload (sorted-keys JSON minus the signature, with
the timestamp normalized so registry round-trips verify identically). What this DOES and
DOES NOT mean:

- **It IS tamper evidence**: any modification of a signed commit's payload after signing -
  message, tree, metrics, tags, even the recorded hash - is detected by `av verify`, on the
  authoring machine AND on any clone (signatures persist server-side and ride clone/pull).
- **It is NOT a trust network**: there is no PKI, no web-of-trust, no identity binding.
  The public key travels WITH the signature, so it attests integrity of the payload, not
  WHO the signer is. Establishing authorship requires authenticating the public key out
  of band (e.g., comparing it against a copy fetched from the author directly).
- **Key loss/rotation**: signatures verify against each commit's EMBEDDED public key, so
  rotating keys never invalidates history; `av verify` additionally reports whether a
  signature was made with THIS repo's current key.
- **Unsigned commits are valid**: signing is opt-in per repository and best-effort by
  design; `av verify` reports UNSIGNED honestly rather than failing.
- **Threat-model boundary**: anyone who can write to `.av/keys/` can sign as you - protect
  it like an SSH private key. Registry compromise lets an attacker DELETE signatures but
  not forge new ones without the private key.

## Supply-chain attestations — verifying a release, not just trusting it

Every tagged release publishes an SBOM and a Sigstore-backed build-provenance
attestation for every artifact — wheels, the sdist, and the `aether-vault-engine` GHCR
image — via `release.yml`'s `github-release`/`build-and-push-docker` jobs
(`anchore/sbom-action`, `actions/attest-build-provenance`, and buildx's own
`provenance: mode=max`/`sbom: true`). None of this requires trusting the maintainer's
own claim — every command below is independently verifiable by anyone with the `gh` CLI
or `cosign`, against GitHub's/Sigstore's own transparency log, not this repo's say-so.

**Verify a wheel or the sdist** (also downloadable from the GitHub Release page, alongside
`aether-vault-<version>.sbom.spdx.json`):

```bash
gh attestation verify aether_vault-<version>-<tag>.whl --repo leon1706-lol/Aether-Vault
```

Each release also carries the provenance bundle as `aether-vault-<tag>.intoto.jsonl`, so a wheel can be checked offline:

```bash
gh attestation verify aether_vault-<version>-<tag>.whl --repo leon1706-lol/Aether-Vault \
  --bundle aether-vault-<tag>.intoto.jsonl
```

Releases cut before the bundle was attached get it from `scripts/backfill_attestations.py`.

**Verify the published engine image**, by digest (from `docker buildx imagetools inspect`
or the GitHub Release notes):

```bash
gh attestation verify oci://ghcr.io/leon1706-lol/aether-vault-engine@sha256:<digest> \
  --repo leon1706-lol/Aether-Vault

# Equivalent with cosign, and how to pull the buildx-embedded SBOM directly off the image:
cosign verify-attestation --type slsaprovenance \
  ghcr.io/leon1706-lol/aether-vault-engine@sha256:<digest>
docker buildx imagetools inspect ghcr.io/leon1706-lol/aether-vault-engine:<tag> --format '{{ json .SBOM }}'
```

The Docker Hub mirror `12leon/aether-vault-engine` carries the same build; attestations are published to GHCR, so verify the digest there
(the digests match because the same push produces both tags).

**What this does and does not mean** (same honesty standard as signed commits above):
it proves the artifact was built by THIS repository's `release.yml` workflow, from the
tagged commit, on GitHub's own runners — not that the code itself is free of bugs or
vulnerabilities (that's what `security.yml`'s scans are for, run BEFORE any of this is
generated). A verification failure means the artifact did NOT come from this repo's
official pipeline — treat it as compromised or mis-sourced, not as a false alarm to
work around.

### Key management and rotation

`av registry keys list` shows every key this repo knows (active + archived) with its
fingerprint (`sha256` of the raw public key, first 16 hex chars, `xxxx:xxxx:xxxx:xxxx`) and
creation time; `av registry keys fingerprint` prints just the active one, for scripting.
`av registry keys rotate` archives the current keypair to `.av/keys/archive/<fingerprint>/`
(never deletes it) and generates a fresh one — old commits keep verifying against their
own embedded (archived) public key, new commits sign with the new one. Rotate on suspected
key compromise, or on a schedule your policy dictates; there is no server-side revocation,
because there is no PKI to revoke against — see "not a trust network" above.

For sharing a signature outside this repo's config, `av registry export-signature <hash>`
produces a standalone `{hash, algo, public_key, sig, canonical_sha256, exported_at}`
record; `av verify <hash> --signature FILE` verifies from that file alone, without needing
local repo config or registry access — useful for a third-party auditor.

### Signature requirement policy

`av policy set <branch> --require-signature` (optionally combined with a metric gate) denies
promotion/merge of a candidate with no valid signature embedded in its OWN commit (exit 16,
`policy_denied`) — a detached signature does not satisfy this, by design: the point is
enforcing that commits landing on a protected branch are themselves signed, not that a
signature exists somewhere. This is still tamper evidence, not an identity check: arming it
raises the bar to "every commit on this branch was signed by someone holding a private key
at commit time," not "signed by a specific, verified person."
