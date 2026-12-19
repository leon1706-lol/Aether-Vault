# To-Do — Objectives Canvas

This is the owner's planning space, not a generated backlog. Whatever is written below is
the current objective(s) and any personal notes/context for it — read it before starting
work in this repo, and treat it as the live brief for what an AI agent should do next.
Expect this file to be rewritten or cleared out entirely as objectives change; it does not
accumulate history (that's what `development/CHANGELOG.md` and `development/Probleme.md`
are for — see `AGENTS.md`).

-----

## Phase 84 (V1.13.0): left before it counts as done

Pull request #53:

- [ ] All required checks green, and the new `sandbox-k8s-live` job. Make it required after two green runs.
- [ ] Merge to `master`, then confirm the code-scanning alert list is empty (the Scorecard alerts close only after merge).
- [ ] Coverage: read the combined number from the `coverage` job and raise `fail_under` (still 99.3).
- [ ] **#214** run `server-tests-windows` ten times and read the watchdog dump if it hangs. **#151** re-check the `log()` probe on the runner.
- [ ] Benchmarks: `commit`, clone + pull and whole-checkpoint fetch (CLI and Python API) are still BAD; `init` is BAD on the CI runner.

## Open decisions

- [ ] **AV-18** Okta and Entra tests wait for your tenants and the `AV_OKTA_*` / `AV_ENTRA_*` secrets (`docs/operations/idp-drill.md`).

## Needs you

- [ ] **Have a lawyer check the license drafts** (the small-company exception on top of PolyForm Noncommercial and the commercial
  license text), together with the terms, privacy, withdrawal and data processing drafts, before anything is sold.

## Later: go live with sales (owner, when possible buyers exist)

Everything is built and switched off. Nothing costs money until these steps are done.

- [ ] Buy the domain (aether-vault.app was not registered on 2026-12-16) and set `site_url`, DNS and mail records.
- [ ] Register the business; fill in the imprint; have terms, privacy, license texts and VAT checked.
- [ ] Rent the server, run `deploy/cloud/deploy.sh`, create the cloud's own admin key.
- [ ] Add bank details and live keys at Stripe and/or Paddle; create products and discounts there.
- [ ] Register the GitHub and Google sign-in apps; switch email to the domain address.
- [ ] Run `av owner launch-check` until it is green, then set `AV_BILLING_MODE=live`.
- [ ] Make one real purchase and one refund yourself.
- [ ] Turn on av-vault-cloud (`cloud_live: true`), take the waitlist note out of the web UI (`CloudWaitlist` on the account
  page), and write to the waitlist.
