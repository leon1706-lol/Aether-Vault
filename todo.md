# To-Do — Objectives Canvas

This is the owner's planning space, not a generated backlog. Whatever is written below is
the current objective(s) and any personal notes/context for it — read it before starting
work in this repo, and treat it as the live brief for what an AI agent should do next.
Expect this file to be rewritten or cleared out entirely as objectives change; it does not
accumulate history (that's what `development/CHANGELOG.md` and `development/Probleme.md`
are for — see `AGENTS.md`).

-----

## Next phase: start here

- [ ] **Pull request #65 (`V1.14.0.15`) is running:** monitor it, fix any bug, and merge it as soon as everything passes, without a tag.

## After that

- [ ] **First release with auto-update (`v1.14.1`, needs your yes):** auto-update and the desktop update files reach users only with a release. Then check that the release has `latest.json` and that this computer updated by itself.
- [ ] **Clean the local registry:** it holds about 9,570 projects, mostly from test runs. Find why tests write to it, then delete them after a backup (needs your yes).
- [ ] **Aether-Quant is not on the local registry** (nor in the backups of 2026-12-20) and has one push waiting. Decide whether to push it.
- [ ] **Remove the leftover development `av.exe`** (1.14.1.dev) in `AppData\Roaming\Python\Python314\Scripts`.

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
