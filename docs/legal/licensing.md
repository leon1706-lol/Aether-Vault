# Licensing boundary

Aether-Vault is source-available under the **PolyForm Noncommercial License 1.0.0**. This page says in plain words
where the free boundary sits. It is not legal advice, and the [`LICENSE`](https://github.com/leon1706-lol/Aether-Vault/blob/master/LICENSE)
text is what binds.

## Free to use

- Personal projects, study, research, hobby work and experiments.
- Use by a charitable, educational, public-research, public-safety, health or government institution, whatever
  the funding source.
- Evaluating the software at a company, including a proof of concept on non-production data.
- Reading, modifying and redistributing the source under the same license.

## Needs a commercial license

- Running Aether-Vault as part of a for-profit product, service or internal production workflow, including
  versioning models or datasets that a company ships or sells.
- Offering it, or a service built on it, to customers, whether hosted or self-hosted for them.

Commercial licensing is arranged with the maintainer; a commercially licensed deployment can then use the
per-tenant plan controls described below.

## What the license does not change

- Your data and models stay yours; the license covers the software, not what you store in it.
- Third-party dependencies keep their own licenses (listed in the release SBOM). `src/json.hpp` is MIT.
- Security fixes are published for everyone, licensed or not.

## Plans in the product

A registry can attach a plan to each tenant (`av tenant entitlements set TENANT --plan team --seats 25`). A tenant
with no plan is unrestricted, so existing deployments are unaffected. A plan limits active users (seats) and the
enabled features (`sso`, `scim`, `audit_export`, `rsi`); a request outside the plan answers `403 entitlement_denied`.
The plans are a way for an operator to run several tenants under different agreements, not a copy-protection layer.

| Plan | Seats | Features |
|---|---|---|
| `community` | unlimited | none of the gated features |
| `team` | 25 | `audit_export` |
| `enterprise` | unlimited | all |
| `custom` | as set | as set |
