# To-Do — Objectives Canvas

This is the owner's planning space, not a generated backlog. Whatever is written below is
the current objective(s) and any personal notes/context for it — read it before starting
work in this repo, and treat it as the live brief for what an AI agent should do next.
Expect this file to be rewritten or cleared out entirely as objectives change; it does not
accumulate history (that's what `development/CHANGELOG.md` and `development/Probleme.md`
are for — see `AGENTS.md`).

-----

# Main Objektive V1.11.0:

Close what is still open after v1.10.0 and finish the desktop app's connection and account screens.

## 1. Known limitations (README "Known Limitations")

- **No-op `status`/`add` is a near-tie with Git LFS** (17 vs 20 ms warm). Serve a no-op `status`/`add` from the native launcher's own
  stat cache without starting CPython, then recapture and delete the bullet once warm is at least 1.5x and cold is no slower.
- **Python-API `fetch` is 40 ms vs MLflow's 30 ms.** Reuse a warm client in the daemon and recapture; if it still loses, keep the
  "MLflow copies a local file" row split and state it in the benchmark table instead of the README.
- **Kubernetes HA drill and live-IdP (Keycloak) jobs have never completed a CI run.** After the push, get `k8s-ha-drill.yml` and the
  Keycloak job green, fix what they find, then delete the bullet.
- **License** stays PolyForm Noncommercial (owner's choice, so the Best Practices "FLOSS license" criterion remains unmet).

## 2. Open problems (`development/Probleme.md`)

- **#214** `server-tests-windows` sometimes hangs at exit after every test passed (partial). Run the Windows server job ten times
  after the push, read the watchdog's thread dump, close whatever holds the process, and mark it fixed.
- **#151** `log()` perf probe fails on this machine only (closed, environmental). Re-check on a clean machine or CI runner.
- **#38** imports commit everything staged, not just the imported path (closed). Decide whether to fix it for real.

## 2c. Desktop app: connection and account

- **Connection menu.** Add a "Connection" item to the app menu (and a link in the web UI top bar) that opens the Connect screen, so the
  registry URL and access token can be changed at any time, with a "Test connection" button.
- **Sign out.** A button that clears the stored token (and URL when wanted) and returns to the Connect screen.
- **Account section.** Show who is signed in (`whoami`: user, tenant, role, plan and token expiry), support SSO sign-in (device-code
  flow, like `av login`), list and revoke API tokens, and show the backend status next to the existing Backend menu.
- **Why the first launch skipped Connect.** The installed app opened the dashboard directly; find out why `needsConnect()` did not fire.
- Tests: vitest for every new component, and a manual run in the installed app.

## 3. GitHub code scanning (Security tab, open on 2026-12-15)

Re-query after the push (`gh api "repos/leon1706-lol/Aether-Vault/code-scanning/alerts?state=open"`), fix what is still real in code, and
dismiss the rest with a written reason. Open alerts then:

- **CodeQL `py/path-injection`** (#3 #4 #8-#16 #24 in `python/av_server/storage.py`, #25 in `server.py`): v1.10.0 added path validation; confirm the
  alerts close on the next scan, otherwise route every disk access through one validated helper that CodeQL recognises.
- **CodeQL `py/url-redirection`** (#20 `sso_saml.py`, #94 `sso_oidc.py`) and **`py/cookie-injection`** (#95 `sso_oidc.py`): same check.
- **CodeQL `py/weak-sensitive-data-hashing`** (#97 `client.py:68`): a token or key is hashed with a fast hash; use a keyed or slow hash, or
  show it is only a cache key and dismiss it.
- **CodeQL `py/clear-text-storage-sensitive-data`** (#93 `cmd_admin.py:249`): the secret is written to disk in plain text; write it 0600 or
  encrypt it, or dismiss as a deliberate local credential file.
- **CodeQL `actions/cache-poisoning`** (#92 `pages.yml:63`): remove the cache from the workflow that runs after another workflow.
- **CodeQL `js/xss-through-dom`** (#91 `website/assets/site.js:53`): build the DOM with `textContent` instead of `innerHTML`.
- **Gitleaks** (#89 `tauri.conf.json`, #90 `desktop/updater.pub`): the updater public key; allowlisted in `.gitleaks.toml`, dismiss as a false positive.
- **Scorecard `BranchProtection`** (#88): needs a second reviewer to score fully, which a solo project cannot have; dismiss with that reason.

## 4. First steps of the phase

Look at the open pull requests (Dependabot's #33-#43 are superseded by v1.10.0: close them after the push) and at the CI of the
V1.10.0 push; fix every failed job locally (`AGENTS.md`, "Start of every phase"). Known at the time of writing: the Windows and the
`server-tests-windows` jobs were still running; `gitleaks`, `lint-workflows`, `Fuzz`, `plugin-tests`, `live-idp`, the nightly compat and
mutation jobs and the Linux suite were fixed in the working tree as V1.10.0.1.
