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
- Commercial use by a company of up to three people, under the [small-company exception](small-company-exception.md) (draft).

## Needs a commercial license

For companies with more than three people:

- Running Aether-Vault as part of a for-profit product, service or internal production workflow, including
  versioning models or datasets that a company ships or sells.
- Offering it, or a service built on it, to customers, whether hosted or self-hosted for them.

A paid plan or license key includes the [commercial license](commercial-license.md) (draft). It is arranged with the maintainer; a commercially licensed deployment can then use the
per-tenant plan controls described below.

## What the license does not change

- Your data and models stay yours; the license covers the software, not what you store in it.
- Third-party dependencies keep their own licenses (listed in the release SBOM). `src/json.hpp` is MIT.
- Security fixes are published for everyone, licensed or not.

## Plans in the product

A registry can attach a plan to each workspace. A workspace with no plan is unrestricted, so existing self-hosted deployments
are unaffected. A plan limits active users, storage and features; a request outside it answers `403`. See
[pricing](../pricing.md) for the plans and their limits.

The plans are a way for an operator to run several workspaces under different agreements, not a copy-protection layer.

## Decision record

Why the project is licensed this way, what stays a draft and what is open before the first paying customer is written down in [`LICENSING.md`](https://github.com/leon1706-lol/Aether-Vault/blob/master/LICENSING.md).
