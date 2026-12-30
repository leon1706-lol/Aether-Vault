# To-Do — Objectives Canvas

This is the owner's planning space, not a generated backlog. Whatever is written below is
the current objective(s) and any personal notes/context for it — read it before starting
work in this repo, and treat it as the live brief for what an AI agent should do next.
Expect this file to be rewritten or cleared out entirely as objectives change; it does not
accumulate history (that's what `development/CHANGELOG.md` and `development/Probleme.md`
are for — see `AGENTS.md`).

-----

## Yours to do (V1.16.0, later)

- [ ] **Second PyPI publisher**, after `aether-vault-plugin-sdk` 1.0.0 is on PyPI and before tag `v1.16.0`: the project's
      Settings, Publishing, GitHub: owner `leon1706-lol`, repository `Aether-Vault`, workflow `release.yml`, environment `pypi`.
- [ ] **Optional repository settings.** Allow Actions to open pull requests; make `driver-macos` and the new CI jobs required,
      or replace the long list by one common check (`scripts/apply_repo_settings.py` shows the change first).
- [ ] **With a mount active:** sleep and wake, log off and on, reboot.
- [ ] **Signing key.** Delete the Desktop copy (`aether-store-signing.key`) once you no longer need it; keep the USB copy safe.
- [ ] **Remove the test VM** (PowerShell as administrator), after the soak results are recorded:
      `$d = (Get-VMHardDiskDrive -VMName av-test).Path; Stop-VM av-test -TurnOff -Force; Remove-VM av-test -Force; Remove-Item $d`

## Still open after V1.16.0

- [ ] Hardware we do not have: a second real PC for sharing, an AMD graphics card, a Mac, a Windows signing certificate.
- [ ] Speed and size goals that were missed are recorded with their numbers in
      [development/BENCHMARKS-driver.md](development/BENCHMARKS-driver.md).
- [ ] CI takes about 45 minutes per full run; the goal was 30. See [development/testing.md](development/testing.md).

## Awaiting: blocked until someone else publishes a fix

- [ ] **6 Dependabot alerts**, CI-only packages, no fixed version yet (checked 2026-12-27): update when one exists.
      orjson: 4 alerts (135 to 138, up to critical) in `requirements/ci/dev-bench.txt`. pillow: 2 alerts (139, 140,
      medium) in `dev-bench.txt` and `dev-plugins.txt`.

## Later: go live with sales (owner, when possible buyers exist)

Everything is built and switched off. Nothing costs money until these steps are done.

- [ ] Buy the domain (aether-vault.app was not registered on 2026-12-16) and set `site_url`, DNS and mail records.
- [ ] Register the business; fill in the imprint; have terms, privacy, license texts and VAT checked.
- [ ] Rent the server, run `deploy/cloud/deploy.sh`, create the cloud's own admin key.
- [ ] Add bank details and live keys at Stripe and/or Paddle; create products and discounts there.
- [ ] Register the GitHub and Google sign-in apps; switch email to the domain address.
- [ ] Run `av owner launch-check` until it is green, then set `AV_BILLING_MODE=live`.
- [ ] Lawyer: the license drafts (small-company exception and commercial text), terms, privacy, withdrawal and data
  processing drafts, the Driver's licence wording and the lawyer notes of the closed Linux module (in its private folder).
- [ ] Buy a Windows code-signing certificate, to release the Windows kernel driver.
- [ ] Test on an AMD graphics card, a Mac and a second PC.
- [ ] Make one real purchase and one refund yourself.
- [ ] Turn on av-vault-cloud (`cloud_live: true`), take the waitlist note out of the web UI (`CloudWaitlist` on the account
  page), and write to the waitlist.
