# To-Do — Objectives Canvas

This is the owner's planning space, not a generated backlog. Whatever is written below is
the current objective(s) and any personal notes/context for it — read it before starting
work in this repo, and treat it as the live brief for what an AI agent should do next.
Expect this file to be rewritten or cleared out entirely as objectives change; it does not
accumulate history (that's what `development/CHANGELOG.md` and `development/Probleme.md`
are for — see `AGENTS.md`).

-----

# Left over from V1.11.0

## After the push

- **Kubernetes HA drill** has not completed a CI run. Trigger `k8s-ha-drill.yml` (a failing run can open a public issue), fix what it finds,
  then delete the README limitation.
- **#214** `server-tests-windows` sometimes hangs at exit after every test passed (partial). Run the Windows server job ten times,
  read the watchdog's thread dump, close whatever holds the process, and mark it fixed.
- **#151** `log()` perf probe fails on this machine only (closed, environmental). Re-check on a clean machine or CI runner.
- **Code scanning:** re-query (`gh api "repos/leon1706-lol/Aether-Vault/code-scanning/alerts?state=open"`), fix what is still real, and
  dismiss the rest with a written reason (Gitleaks #89/#90 are the updater public key, Scorecard #88 needs a second reviewer).
- **Dependabot** #44-#47: re-check once master is green and fold in what passes.
- **Benchmarks:** `benchmarks.yml` does not open a pull request with new numbers, because `tests/test_ci_policy.py` forbids CI commits.
  Decide whether to allow that; `av docs sync --check` already fails on a stale number.

## Next phase: benchmarks where Aether-Vault is not ahead

A verdict of GOOD means at least 1.5x better than the best competitor; everything below is under that.

- [ ] **Fetch whole checkpoint, Python API: BAD** (more than 1.5x behind). 34.2 ms against MLflow's 22.2 ms (2026-12-17; the
  published run of 2026-12-13 had 28.9 ms against 23.9 ms). The partial-fetch claim fails with this number: find out whether it is
  a slowdown in V1.11.0 or noise, then speed it up or say so in the README, and re-publish `development/BENCHMARKS.md`.
- [ ] **No-change `status`: about level.** 16.3 ms against Git LFS 19.1 ms (2026-12-17).
- [ ] **No-change re-`add`: level.** 18.5 ms against Git LFS 18.6 ms (2026-12-17).

All nine benchmarks were run on 2026-12-17; the other rows with a competitor number are ahead. Not counted: storage after the
first commit (the same for every tool, nothing to deduplicate yet).

## Needs you

- `av owner init` (writes the admin key to the Desktop) and `av owner license-keygen` (license keys cannot be issued before it).
- GitHub: set the Actions secrets `TAURI_SIGNING_PRIVATE_KEY`, `TAURI_SIGNING_PRIVATE_KEY_PASSWORD` and `WIKI_TOKEN`.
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
