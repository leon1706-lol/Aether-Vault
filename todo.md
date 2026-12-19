# To-Do — Objectives Canvas

This is the owner's planning space, not a generated backlog. Whatever is written below is
the current objective(s) and any personal notes/context for it — read it before starting
work in this repo, and treat it as the live brief for what an AI agent should do next.
Expect this file to be rewritten or cleared out entirely as objectives change; it does not
accumulate history (that's what `development/CHANGELOG.md` and `development/Probleme.md`
are for — see `AGENTS.md`).

-----

## Phase 84 (V1.13.0): left to check after the push

These need a CI run on the `phase-84` pull request:

- [ ] All required checks green, and the new `sandbox-k8s-live` job (AV-02, never run on a real cluster yet). Make it required after two green runs.
- [ ] The 13 code-scanning alerts fixed in code read as closed (CodeQL on the PR; Scorecard after merge). Then dismiss #88 with the reason
  in `SECURITY.md`.
- [ ] Coverage: read the combined number from the `coverage` job and raise `fail_under` (still 99.3; the Windows-only local run is 99.1%).
- [ ] **#214** run `server-tests-windows` ten times and read the watchdog dump if it hangs. **#151** re-check the `log()` probe on the runner.
- [ ] `gh workflow run k8s-ha-drill.yml --ref phase-84` against the non-root chart.
- [ ] `gh workflow run benchmarks.yml --ref phase-84`: the four BAD rows (`init`, `commit`, clone + pull, whole-checkpoint fetch) are only
  measurable there. `init` and `clone` now write their config once; no row is claimed fixed until re-captured.
- [ ] Before tagging: benchmark capture and `scripts/append_perf_history.py` (the release gate fails on both until then).
- [ ] Desktop app: check the API Docs button in a built app.

## Open decisions

- [ ] Benchmarks still level, not GOOD, and not profiled in this phase: whole-checkpoint fetch through the Python API (against
  MLflow), no-change `status`, no-change re-`add`.

- [ ] **AV-18** Okta and Entra tests wait for your tenants and the `AV_OKTA_*` / `AV_ENTRA_*` secrets (`docs/operations/idp-drill.md`).
- [ ] Compression is in (about 1.4x on bf16 weights: OK, not GOOD). Downloads and server storage stay raw; compressing them is a later step.
- [ ] SAML single logout revokes by NameID for a `user:write` caller; it does not parse an IdP's signed LogoutRequest.

## Needs you

- GitHub: set the Actions secret `WIKI_TOKEN` (the Tauri signing secrets are set).
- Try the installed desktop app once (it was checked as a built binary, not through the installer).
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
