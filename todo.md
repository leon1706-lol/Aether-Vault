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
