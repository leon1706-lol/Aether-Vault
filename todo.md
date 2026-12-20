# To-Do — Objectives Canvas

This is the owner's planning space, not a generated backlog. Whatever is written below is
the current objective(s) and any personal notes/context for it — read it before starting
work in this repo, and treat it as the live brief for what an AI agent should do next.
Expect this file to be rewritten or cleared out entirely as objectives change; it does not
accumulate history (that's what `development/CHANGELOG.md` and `development/Probleme.md`
are for — see `AGENTS.md`).

-----

## Still to watch before this phase passes (v1.14.0, as of 2026-12-20)

In this order. The first release run stopped at its install check and published nothing.
The vault-first desktop app (`V1.14.0.10`) is part of pull request #64.

- [ ] Pull request #64 (release fix and the last local changes): all checks green, `CodeQL` no longer "neutral", then merge.
- [ ] Every workflow on the new `master` commit is green.
- [ ] Old release run 50623952627: its Docker image build has finished, so it cannot overwrite the new images.
- [ ] Delete the `v1.14.0` tag on GitHub and push it again on the new `master` commit (needs your yes).
- [ ] Release run: all three install checks, the AV Main upgrade check, PyPI (`aether-vault` and `aether-vault-lite`
  show 1.14.0), the GitHub release, desktop installers for Windows, macOS and Linux, Docker images, wiki and the
  rollback drill. The steps after the install check have never run for this version.
- [ ] The website and docs show the new logo and slogan after the deploy.
- [ ] Update the local `av`, the registry engine and the desktop app; check that Aether-Quant still works (its own
  environment pins `av` 1.7.1). A database backup from before the update: `C:\Users\Administrator\aether-vault-backup-2026-12-20.dump`.
- [ ] Code-scanning alert #122 is closed (dismiss with the reason: the token file is readable by its owner only).

## Needs you

- [ ] **Upload the banner as the repository's social preview** (next phase): after the next push, go to GitHub → Settings →
  General → Social preview and upload `development/brand/banner.png`. A push cannot set it.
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
