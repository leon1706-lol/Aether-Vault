# AGENTS.md — guidance for AI coding agents working in this repository

**Aether-Vault**: high-performance artifact version-control for ML (models/datasets),
autonomous-training focus. Read this before changing anything.
`Aether-vault-Obsidian-Vault/Essential-Tasks.md` is the wrap-up checklist this file
defers to — part of the contract, not optional.

## Before touching anything

- **`todo.md`** (repo root) — owner's live planning canvas, current objective(s) in plain
  language. Check first. Not a generated/permanent backlog — gets rewritten/cleared as
  objectives change, so an empty file isn't "nothing to do": ask, or fall back to
  `development/CHANGELOG.md`'s newest entry for context.
- **Sub-readmes** — every folder has one; read it before touching that folder.
- **`development/*.md`** — structure/plan context, read all of them.
- **`Aether-vault-Obsidian-Vault/`** — generated dependency/function graph for
  orientation; can be stale, cross-check against source.

## Start of every phase

Before any new work, in this order: (1) list open pull requests (`gh pr list`), Dependabot's first, and merge or fold in each one
that passes; (2) check the last pushed commit's CI (`gh run list --branch master`) and, if any job failed, reproduce and fix it locally
before starting the phase; say in the report whether the whole CI passed or what failed; (3) run `python scripts/security_status.py`
and close what it lists first: it must show no open pull request from Dependabot, no open alert and no failed workflow.

## Non-negotiables

1. **Single commit writer.** Every commit (CLI, SDK, watch, plugins) funnels through
   `python/av_engine/commitpath.py::commit_staged()` → `_finalize_commit()`. No second payload/persist path.
2. **Single restore path.** Working-tree writes go through `av_engine/materialize.py::_materialize_tree()`.
3. **Offline resilience is sacred.** A network failure queues work (`.av/pending_push`),
   never loses it. `unreachable_queued` = safe, not an error.
4. **Contracts are versioned.** JSON envelope shapes, exit codes 10–22 (17-20 are the RSI
   additions, 22 is tenancy, 21 is reserved-then-activated — see `docs/agents/for-agents.md`),
   `.avh` (`avh_version`), and HTTP payloads are user-facing. Additive only, MINOR bump +
   CHANGELOG entry.
5. **Nothing is done until verified.** New behavior needs its own tests (`pytest tests/ -q`
   green) *and* a manual real-CLI repro in a scratch repo outside this checkout — unit
   tests alone have missed real bugs here before. Full sequence (debug → tests → docs →
   vault regen → sanity check) is in `Aether-vault-Obsidian-Vault/Essential-Tasks.md`; run
   it before declaring done.
6. **Coverage is 100% after every phase, on everything.** Before a phase is done, line coverage is
   100% for `python/`, `scripts/`, `webui/src` and the C++ in `src/` (vendored `json.hpp` excluded), and
   branch coverage may not drop. Measure the combined run (`av test --cov`, the CI `coverage` and
   `cpp-coverage` jobs, `cd webui && npx vitest run --coverage`) and write tests for every missing line.
   Exclude a line only when no test can reach it (a race, a platform branch the combined run
   cannot cover), with the reason on the same line (`# pragma: no cover - why`,
   `// GCOVR_EXCL_START why`). Raise `fail_under` in `pyproject.toml` to the new value; never lower it.

7. **Architecture.** A feature is an area folder (`python/av_areas/<area>/`) with one `area.py`; everything it does is an
   operation run by `av_core.operations.run` on every surface; imports only go down (base, engine, areas, frames). Start
   with `scripts/new_area.py` and `new_operation.py` (`docs/development/add-a-feature.md`), regenerate with
   `scripts/build_registry.py`, search before creating, share instead of copying. The full rules are chapter A0 of
   `development/architecture.md`; `tests/test_structure.py` and `scripts/duplication_check.py` enforce them.

## Where things live

| Area | Path |
|---|---|
| Features | One area each in `python/av_areas/<area>/`: commands, services, SDK methods, routes, tables (`registry.py` is generated) |
| CLI commands | `python/av_areas/<area>/command/`; `av_cli/cmd_*.py` only keep the 1.16 names; old module paths in `av_core/moved.py` |
| Engine | `python/av_engine/` (the vault on this computer: `commitpath.py` is the one commit writer, `materialize.py` the one restore path) |
| Command frame | `python/av_cli/core.py` (envelope helpers, `fail`, the root group); `av_core/errors.py` holds the exit codes |
| Semantic diffs | `python/av_engine/semdiff.py` |
| Agent SDK | `python/av_sdk/` (`from av_sdk import Repo`) |
| Editions and packaging | `python/av_engine/editions.py` (what is AV Lite vs AV Main), `repoformat.py`; `packaging/aether-vault/` (the Main package) |
| AV Driver | `packaging/aether-vault-driver/` (`av_driver`; imports only `av_sdk.storage`), commands in `python/av_areas/system/command/` (`driver/`, `fs.py`), `av_cli/driver_frame.py`; `av_engine/quiet.py`; docs `docs/driver/`; kernel module `packaging/aether-vault-kmod/` (GPL-2.0, that folder only) |
| Server | `python/av_server/app.py`, `routes/`, `services/`; tables in `models/`, migrations in `migrations/versions/` |
| Research toolkit | Area `runs` (inspect, units, sweep, compare, card, repro) and area `research` (heads `aero`/`physics`/`math`/`quant`), in `python/av_areas/`; shared readers in `python/av_engine/sci/`; machine in the area `system`; results recorded via `recording.record_report` -> `commit_scoped_paths` (see `docs/guide/research-toolkit.md`) |
| Formal specs | `formal/` (Lean 4 + Mathlib; `av prove`); cases in `tests/formal_cases/`; inventory `formal/inventory.json`; matrix `development/verification.md` |
| Fuzz targets | `fuzz/targets.py` + `fuzz/corpus/` (Python), `fuzz/cpp/` (libFuzzer) |
| Logo / brand | Edit only `development/brand/logo.svg`, then run `python scripts/build_brand.py` (renders every copy: site, docs, web UI, desktop icons; `--check` verifies); the terminal ASCII art stays the legacy one (`development/brand/legacy/`); see `development/brand/README.md` |
| This computer | Area `system` (`python/av_areas/system/`): edition, upgrade, hardware, device, quiet mode, workspace bucket, local backend, daemon, watch, doctor, ask, docs maintenance, completion, help |
| Accounts, plans, selling | Area `accounts` (`python/av_areas/accounts/`; its `server/`: sign-in, billing, licenses, owner tools), `av_core` `plans.json`/`pricing.py`, `av_server/plan_rules.py`; client `av_engine/accounts_store.py` and the area's `command/` and `service/`; cloud package `deploy/cloud/`; prices only in `plans.json` (`av docs sync` refreshes the tables) |
| Docs site | `docs/` + `mkdocs.yml`; `docs/reference/` is generated by `scripts/build_docs.py` (never edit by hand) |
| Desktop app | `desktop/` (Tauri 2 shell around the static-exported `webui/`; updater key in git-ignored `desktop/.updater.key`) |
| Website + wiki | `website/` templates, rendered by `scripts/build_site.py` (https://leon1706-lol.github.io/Aether-Vault/); `scripts/build_wiki.py` generates the GitHub wiki; both run from CI |
| Examples | `examples/` (tiny real inputs per research head, rebuilt by `examples/make_examples.py`, golden-tested) |
| Migration and integrations | `python/av_integrations/` (engine `migration/`, sources `adapters/`, `bridges/`, Plugin Store client `plugins/`, rules `rules/` with Lean specs); commands, services and server routes in the area `python/av_areas/integrations/` (with webhooks); server `holds.py`; docs `docs/integrations/` |
| Plugin SDK and Store | `packaging/aether-vault-plugin-sdk/` (Apache-2.0, standard library only), `store/`, `scripts/build_store.py`, `integrations/` (CI, Grafana, Prometheus) |
| Framework plugins | `python/av_plugins/` (training, notebook and pipeline plugins) — seam is `_shared.commit_scoped()`/`push_pending()`, never `commit_staged` directly; new plugin follows `python/av_plugins/README.md`'s recipe |

## Conventions

- Commands: click, in the area's `command`, lazy imports inside function bodies.
- Agent-facing output: `emit_json/fail` from core; never print human text in json mode.
- DB changes: append an Alembic revision (`0003…`), update `test_migrations.py` heads.
- Docs move with code: the generated CLI reference (`docs/reference/`) plus the README area table, architecture.md contracts,
  infrastructure.md env vars, CHANGELOG.md release entry, Probleme.md only for real bugs.
- **Probleme.md entries: condensed, not narrated.** Every entry is title + severity/status
  line + **Problem**/**Fix**/**Verification**, each section **~1-3 sentences** — the
  finding, the change, the proof, nothing else. No blow-by-blow of hypotheses tried,
  investigation narrative, or restated code. This is a MUST going forward, not a style
  preference: condense at write time, don't write long and condense later.
- **CHANGELOG.md entries: condensed, not narrated.** Same rule as Probleme.md, same
  reason. Newest release first; schema `## vX.Y.Z — YYYY-MM-DD · Phase N`, a one-line
  summary, then `### Added` / `### Changed` / `### Fixed` with bold-led bullets (untagged
  early phases are grouped under `v0.x`; `scripts/release_gate.py` checks the newest
  heading). Each bullet is **~2 sentences, a bit more only if the task genuinely needs
  it** — what changed and why it matters, not file lists, investigation narrative, or
  verification play-by-play. Condense at write time; don't write long and fix it up later.
- **Modeled logic keeps its spec.** Changing a module that `formal/inventory.json` marks `spec:<Target>` means updating
  `formal/AetherVaultFormal/<Target>.lean`, running `av prove --regen-cases`, and keeping `av test --formal` green; a new
  top-level function outside `cmd_*.py` needs an inventory entry (`python scripts/formal_inventory.py --draft`). Generated
  docs follow the same rule: `python scripts/build_docs.py` and `python scripts/docs_facts.py --write` after CLI or count changes.
- **Comments: short and precise.** A comment earns its place by telling a
  reader something the code can't — a non-obvious *why*, an invariant, a real gotcha.
  Useless (restates the code, or narrates process — "found live", "see Probleme.md #N")
  → delete; that history belongs in git log/CHANGELOG/Probleme.md. Somewhat useful →
  state the fact in ≤2 sentences. Genuinely important (safety/security/concurrency
  invariants, a bug class that recurs without the reasoning, a cross-file contract) →
  keep in full — use judgment, don't cap by rule. Applies to every non-`.md` file;
  never touch a vendored file's own comments (e.g. `src/json.hpp`).
- **One phase = one major commit; the fourth number is for what comes after the push.**
  All of a phase's work (code, tests, docs, vault regen) lands as a single commit,
  `V1.8.0: ...`, never split into per-step sub-commits. The fourth number marks only the
  follow-ups to a pushed phase, mainly CI fixes: `V1.8.0.1: ci fix ...`, `V1.8.0.2: ...`,
  counted from the first follow-up (`git log --oneline --grep "^V1.8.0"` shows how many
  there are). It is for commit messages only: tags, the setuptools-scm version, the
  CHANGELOG heading and Probleme.md entries keep three (`v1.8.0`, `## v1.8.0 — 2026-12-01 · Phase 78`).
- **Domain tools live under their head command; general tools stay top-level.** Anything
  specific to one research domain goes under `av <domain> <verb>`: currently `aero`,
  `physics`, `math`, `quant`. Options are `--flags` on the verb, never a third level.
  Each head has a pip extra of the same name (`pip install aether-vault[quant]`). Tools
  useful across domains (`inspect`, `compare`, `sweep`, `card`, `repro`, `units`,
  `diff --content`) stay top-level. A new domain means a new head and a new extra, not new
  top-level verbs.

---

## Agent contracts (stable, versioned)

Agents are first-class operators. Everything below is a stable, versioned contract —
breaking changes follow the CLI's MINOR-grace policy (see VERSIONING.md).

### JSON envelopes + exit codes

Prefix any agent-surface command with `--output json`:

```json
{"ok": true, "data": {…}, "error": null,
 "meta": {"command": "commit", "version": "1.2.0"}}
```

Failures: `ok:false`, `error.code ∈ {not_a_repo, nothing_to_commit, auth_failed,
unreachable_queued, merge_conflict, validation, policy_denied}`, exit codes `10–16`
respectively (`0` ok, `2` usage). `unreachable_queued` = safe, persisted locally and
queued for `av push`. RSI additions: `budget_exhausted` (17, `av budget consume` over a
limit), `frozen` (18, `av freeze on` pauses promotions/self-edits), `review_required`
(19, `av improver promote`'s reviewer gate denied), `scope_denied` (20, server-side
token-scope 403). `plan_required` (23, the plan ended or is full; queued work is kept) and `account_locked`
(24, PIN lock on) come from accounts. `format_unsupported` (25, repository written by a newer av),
`integrity_failed` (26, data does not match its hash) and `edition_required` (27, needs AV Main; AV Lite agents get the
core commands and the SDK) arrived in v1.14.0. `driver_required` (28, AV Driver, one of its modules or the filesystem driver is missing, off or switched off) and `mount_failed` (29, a mount could not be made or kept) arrived with AV Driver 1.0. `migration_incomplete` (30, a migration paused or left items failed; resumable) and `plugin_refused` (31, a plugin failed the signature, trust, permission or compatibility check) arrived in v1.16.0. `tenant_denied` (22, credential valid but doesn't own the target
`project_id` — `AV_TENANCY_ENFORCE=1` only). `login_required` (21, `av login`'s SSO
device-code flow timed out — distinct from `auth_failed`, a *rejected* not missing
credential). Full table: `docs/agents/for-agents.md`.

Every CLI command supports `--output json` except `watch` (NDJSON — one envelope per
auto-commit, not per invocation) and the dev-only `test`/`benchmark`/`webui` (see
`docs/agents/contracts.md`'s exemption list). Research toolkit (V1.8.0, `docs/guide/research-toolkit.md`): inspect · units · sweep · compare · card · repro · migrate · hardware · `diff --content` · heads `aero`/`physics`/`math`/`quant`. Migration and plugins (V1.16.0, `docs/integrations/`): migrate sources/discover/scan/plan/run/resume/status/report/verify/certificate/sync/cutover/suggest/export/to/from/org · connection · bridge · plugin · hold. Core: status · add · commit · push · fetch · diff · run
start/finish/list/show · context note/show/validate/export/search · env snapshot/replay ·
policy set/list/remove/promote --dry-run · registry export/keygen/attest/verify · auth
doctor/rotate · audit list/export/prune --dry-run · daemon start/stop/status/restart
(V1.5.0, **auto-spawns by default since V1.6.0** — `AV_NO_DAEMON=1` to disable; see
`development/architecture.md`'s Daemon Contract; transparently accelerates
add/status/commit/push/fetch/unstage/log/diff/context/run, changes no output/exit-code
shape). **RSI control plane** (see
`docs/agents/rsi-operator-guide.md`): improver register/propose/review/apply/rollback/promote/
lineage · canary register/run/status · freeze on/off/status · incident rollback · eval
register/freeze/score/reveal/adapter · task propose/accept/reject · plan create/attach/
validate · budget set/consume · scheduler queue · review approve/reject · critique add/
resolve/waive · lineage link/show · search runs · strategy add/search · lessons update/
show · blackboard post/resolve · sandbox run/status/cancel/logs/queue · replay-actions ·
tools manifest show/set/verify · policy pack publish/show/log/verify. **Enterprise
readiness** (see `docs/operations/enterprise-operator-guide.md`): tenant
create/list/show/update/suspend · user list/show/create/suspend/delete · role
list/show/create/grant/revoke · token create/list/revoke · admin backup
create/verify/restore. **SSO/SCIM/audit integrity**: login/logout/whoami · idp
add/list/show/test/remove · scim status/token create/revoke · audit verify.
`tests/test_contract_matrix.py` walks every command asserting `--output json` never
mixes human text with the envelope — check it before adding a new command.

### Python SDK — `from av_sdk import Repo`

Drives the same single commit path as the CLI; same dict payloads.

```python
from av_sdk import Repo

with Repo("/path/to/repo") as r:
    r.add("checkpoints/")            # stages via hashing core (layers/CDC)
    started = r.run_start("sweep-7") # commits now auto-tag run:<id>
    c = r.commit("epoch 12", metrics={"val_loss": 0.31}, no_upload=True)
    r.run_finish(metrics={"final_loss": 0.29})
    summary = r.diff_semantic()["summary"]
    r.context_note("LR 3e-4 diverged at step 9k — keep 1e-4")
```

Errors raise `SDKError` with `.code/.message/.exit_code`.

### Runs & lineage

`av run start` → every commit files under the run server-side (lazy-created if unseen).
`AV_RUN_ID=<id>` joins any process' commits with zero integration. Lineage: `--parent
<run-id>`; code provenance (git remote/sha/dirty) captured automatically when available.

### Event stream + webhooks

```bash
curl "http://localhost:8000/api/events?since=0&project_id=…&kinds=commit&wait=25"
```

Ordered, resumable by event `id`; long-poll with `wait`. Webhooks: POST signed
`X-AV-Signature: hex(hmac-sha256(secret, body))`; manage via `av webhooks
add/list/remove/test`. Failed deliveries persist in a server-side ledger with automatic
retry + dead-lettering — observe via `GET /api/admin/webhook-deliveries`.

### Signed commits + audit

`av registry keygen` (needs `[sign]`) → commits auto-signed (ed25519 over the canonical
payload, rides clone/pull); `av verify <hash>` checks anywhere — tamper evidence, not a
trust network. Query who-did-what-with-what-outcome: `GET
/api/admin/audit?action=…&since=…` or `av audit list --action commit.push`.

### `.avh` v2 — context memory

`av handoff` writes `handoff.avh`: lineage (run + git code pointer), semantic_summary of
the latest change, replay recipe, metric trend tail, append-only
`context_memory.notes`. Read it to inherit predecessor intent; extend with `av context
note`. Validate any document: `av context validate`.

### Guardrails you should arm

Autonomous loops must not self-promote blindly:

```bash
av policy set main val_loss "<" --baseline-ref "main~1"
av promote <candidate> --into main     # exit 16 on DENY
```

### Quick reference

| Task | Command | SDK |
|---|---|---|
| inspect | `av --output json status` | `r.status()` |
| stage | `av add p/` | `r.add("p/")` |
| persist | `av --output json commit -m m [--no-upload]` | `r.commit(...)` |
| drain | `av push` | `r.push()` |
| prefetch | `av fetch p/ [--layer L] [--all]` | `r.fetch(["p/"], layers=[...])` |
| what moved | `av diff v2` | `r.diff_semantic("v2")` |
| group work | `av run start/finish` | `r.run_start/run_finish` |
| remember | `av context note …` | `r.context_note(...)` |

---

## Wrap-up checklist

Run the full sequence in `Aether-vault-Obsidian-Vault/Essential-Tasks.md` (scratch-repo
debug → tests → docs → vault regen → sanity check) — canonical detail, don't duplicate
here. Two things it doesn't say explicitly:

- Update `av --help` and the README's CLI area table for any added or changed command (the full reference is generated: `python scripts/build_docs.py`).
- Coverage: confirm rule 6 (100% lines, branches not dropped) from a fresh combined measurement and ratchet `fail_under`.
- Docker: rebuild the image yourself when a change needs it (server code, Dockerfile, dependencies) and
  say so afterwards; never rebuild just to measure something else.
- Ask, don't act: tell the user when a commit should be saved — never commit or push unprompted.
