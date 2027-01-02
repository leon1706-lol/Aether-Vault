# For agents

A minimal, working recipe for driving Aether-Vault from an autonomous loop — plus the
exit-code registry every command and the SDK share. See `docs/agents/contracts.md` for the
published JSON schemas each payload below validates against, and `docs/getting-started/first-repo.md` for
the full narrative walkthrough (init → train → run → snapshot → promote → handoff → next
agent).

## Two equivalent surfaces

Every operation below works identically as a CLI subprocess call (`av --output json ...`)
or as a direct Python import (`from av_sdk import Repo`). Pick whichever fits your
runtime — a shell-based agent and a Python-native one get the same payload shapes, the
same error codes, and the same single-writer commit path underneath
(`python/av_engine/commitpath.py::commit_staged()`). `tests/test_av_sdk.py`'s parity tests pin
this equivalence for `status`/`add`/`commit`/`push`/`fetch`/`log`/`diff_semantic`/
`context_note`/`handoff_dict` — if a payload ever drifts between the two, that's a test
failure there, not a spec you have to read case-by-case.

## Minimal recipe

**Shell:**

```bash
av init --mode local --yes --no-repl
av add checkpoint.safetensors
av --output json run start my-experiment
av --output json commit -m "epoch 12" --metric val_loss=0.31
av --output json context note "LR 3e-4 diverged at step 9k — keep 1e-4"
av --output json run finish --metric final_loss=0.29
av --output json handoff --publish
```

**Python (`av_sdk`):**

```python
from av_sdk import Repo, SDKError

with Repo("/path/to/repo") as r:
    r.add("checkpoint.safetensors")
    started = r.run_start("my-experiment")   # commits from here auto-tag run:<id>
    try:
        c = r.commit("epoch 12", metrics={"val_loss": 0.31})
    except SDKError as e:
        # e.code is one of the registry below; e.exit_code is the matching CLI exit code
        raise
    r.context_note("LR 3e-4 diverged at step 9k — keep 1e-4")
    r.run_finish(metrics={"final_loss": 0.29})
    r.publish_handoff()   # opt-in — notes can hold private reasoning, nothing publishes
                          # them without this call
```

Both snippets do the same thing: stage a file, start a run, commit under it, leave a
note for the next agent, finish the run, and publish a `.avh` handoff document so
whoever (or whatever) picks this up next inherits intent without re-deriving it.

## A full loop: status, add, commit, gate, promote, handoff

A complete, runnable loop. It trains three steps, commits each with its metric, **promotes only improvements** by tagging
them, and ends by writing the handoff document for whoever continues. Run it in an initialised repository (`av init --mode local`);
it needs no registry. With one configured, replace the metric comparison by a server-side policy and `av promote` (exit 16 on a
denial; see the guardrails below) and call `r.publish_handoff()` instead of `r.handoff_dict()`.

```python
from pathlib import Path

from av_sdk import Repo, SDKError

LOSSES = [0.50, 0.40, 0.45]  # stand-in for the metric your training step returns


def train(step: int) -> float:
    Path("model.bin").write_bytes(f"weights {step}".encode() * 2000)  # stand-in for a real checkpoint
    return LOSSES[step]


with Repo(".") as r:
    r.run_start("agent-loop")  # every commit below auto-tags run:<id>
    best = None
    for step in range(3):
        loss = train(step)
        if r.status()["staged"]:  # leftovers from a failed step would ride this commit
            raise SystemExit("unexpected staged files")
        r.add("model.bin")
        try:
            r.commit(f"step {step}", metrics={"val_loss": loss}, no_upload=True)
        except SDKError as e:
            if e.code == "nothing_to_commit":
                continue
            raise  # e.code / e.exit_code follow the registry below
        if best is None or loss < best:  # the gate: only a better model is promoted
            best = loss
            r.tag(f"best-{step}", message=f"val_loss {loss}")
    r.context_note(f"best val_loss {best}; step 2 regressed, keep the step 1 settings")
    r.run_finish(metrics={"best_val_loss": best})
    handoff = r.handoff_dict()  # lineage, semantic summary, replay recipe, notes
    print("best", best, "| tags:", [t["name"] for t in r.tags("best-*")], "| handoff v" + handoff["avh_version"])
```

## Error / exit-code registry

Every failure — CLI exit code, JSON envelope `error.code`, and a matching
`av_sdk.exceptions` subclass — comes from this one table:

| `error.code` | exit code | SDK exception | Meaning |
|---|---|---|---|
| `not_a_repo` | 10 | `NotARepoError` | No `.av/` at the given path |
| `nothing_to_commit` | 11 | `NothingToCommitError` | Nothing staged |
| `auth_failed` | 12 | `AuthFailedError` | Registry rejected the request (401) — see `av auth doctor` |
| `unreachable_queued` | 13 | `UnreachableQueuedError` | **Not a failure of your work** — see below |
| `merge_conflict` | 14 | `MergeConflictError` | Conflicting changes; `error.data` carries remediation |
| `validation` | 15 | `ValidationError` | Bad input (unknown ref, malformed flag, policy misconfiguration) |
| `policy_denied` | 16 | `PolicyDeniedError` | `av promote`/`av merge` blocked by an armed policy |
| `budget_exhausted` | 17 | `BudgetExhaustedError` | `av budget consume` reports a dimension now over its limit — the spend is recorded either way, never lost |
| `frozen` | 18 | `FrozenError` | Project is frozen (`av freeze on`) — `av promote`/`av improver register\|propose\|apply`/`av policy pack publish` are paused |
| `review_required` | 19 | `ReviewRequiredError` | `av improver promote`'s `require_review` gate denied — nobody has approved this candidate yet (distinct from `policy_denied`: "get it reviewed" is a different remediation than "the metrics/signature don't qualify") |
| `scope_denied` | 20 | `ScopeDeniedError` | Token authenticated but lacks the required scope — the server returned 403 (e.g. `av freeze on/off` needs the `admin` scope) |
| `login_required` | 21 | `LoginRequiredError` | `av login`'s SSO device-code flow timed out with no approval — distinct from `auth_failed` (12), which is a *rejected* credential, not a missing one |
| `tenant_denied` | 22 | `TenantDeniedError` | Your credential authenticated fine but doesn't own the target `project_id` — the server returned 403 (`AV_TENANCY_ENFORCE=1` deployments only; enforcement is off by default) |
| `plan_required` | 23 | `PlanRequiredError` | The workspace is read-only (trial, subscription or license ended) or its plan has no room. Queued commits are kept; `av push` delivers them once the plan allows. |
| `account_locked` | 24 | `AccountLockedError` | The account's PIN lock is on: run `av account unlock`. Local commits still save and queue (exit 0, `queued_reason: account_locked`). |
| `format_unsupported` | 25 | `FormatUnsupportedError` | The repository was written by a newer av (`format` or `min_client` in `.av/config`). Read commands still work; upgrade av to write. |
| `integrity_failed` | 26 | `IntegrityError` | Stored or received data does not match its hash (`av fsck`, a clone or pull from a registry). Nothing from it was stored. |
| `edition_required` | 27 | `EditionRequiredError` | The command needs AV Main: `av edition --set main`. |
| `driver_required` | 28 | `DriverRequiredError` | AV Driver, one of its modules, or the filesystem driver is missing, disabled or switched off. The message names the command that fixes it. |
| `mount_failed` | 29 | `MountFailedError` | A mount could not be made or kept (bad mount point, name taken, adapter error). Nothing was changed in the repository. |
| `migration_incomplete` | 30 | `MigrationIncompleteError` | A migration paused, or some items failed. The source is unchanged and the run can be resumed. |
| `plugin_refused` | 31 | `PluginRefusedError` | A plugin was refused because of its signature, trust, permissions or compatibility. Nothing was installed or run. |
| — | 0 | — | Success, **including a queued commit** — see below |
| — | 2 | — | Click's own usage error (missing/bad CLI argument) — not part of this registry |

```python
from av_sdk import Repo, SDKError
from av_sdk.exceptions import NotARepoError, PolicyDeniedError

try:
    with Repo(path) as r:
        r.commit("...")
except NotARepoError:
    ...  # branch on the specific failure
except SDKError as e:
    ...  # or catch everything and read e.code / e.exit_code
```

**`unreachable_queued` is not an error to react to as a failure.** AGENTS.md
non-negotiable #3: any network failure queues the commit locally
(`.av/pending_push`) rather than losing it — `av commit`/`av push` (and
`Repo.commit()`/`Repo.push()`) exit **0** when this happens, with
`data.queued: true` / `data.queued_reason` telling you why. Treat it as "safely
persisted, will sync when the registry is reachable," not as something to retry
in a loop — `av push` (or the next successful commit) drains the queue on its own.

## Guardrails an autonomous loop should arm

Before letting a loop self-promote, set a policy so a regression can't land unattended:

```bash
av policy set main val_loss "<" --baseline-ref "main~1"
av promote --dry-run --into main   # preview the decision without touching anything
av promote --into main             # exit 16 (policy_denied) on DENY
```

Three worked `.av/policies.json` shapes (metric gate, signature gate, both combined) live
in `examples/policies/` — copy one in directly or use it as a reference for `av policy set`.

## RSI control plane

Versioning the IMPROVER (the agent's own code/prompts/tools/policy), not just the model
it produces, is a separate surface — `av_sdk.Repo` gained one method per write-capable
RSI operation (`improver_propose`/`improver_apply`/`improver_promote`, `canary_run`,
`review_submit`, `budget_consume`, `lessons_update`, `sandbox_run`, …), each raising the
same typed `SDKError` subclasses as the substrate:

```python
from av_sdk import Repo, SDKError

with Repo(".") as repo:
    try:
        repo.improver_promote(candidate_id)
    except SDKError as e:
        if e.code == "review_required":       # exit 19 — get it reviewed, don't retry
            ...
        elif e.code == "budget_exhausted":     # exit 17 — the spend was still recorded
            ...
```

`docs/agents/rsi-operator-guide.md` is this page's RSI counterpart — the same continuous-path
walkthrough, covering propose→apply→canary→dual-gate-promote→review→promote→lessons→
budget-stop end to end; `examples/rsi_loop/` is the same narrative as a deterministic,
runnable reference agent with no LLM key.

## Memory-related surfaces (V1.6.3)

- `av --output json doctor --resources` adds a `resources` object to the doctor envelope
  (`null` without the flag): `rss_mb`, `peak_rss_mb`, `total_ram_mb`, `available_mb`,
  `daemon.{running,rss_mb,peak_rss_mb}`, `stage_workers_effective`, `stage_buffer_mb`,
  `stage_worker_budget_mb`, `stage_peak_estimate_mb`, `recommended_profile`
  (`lowmem`|`default`) and `recommendations[]` — an agent on a small box can read these
  and export `AV_STAGE_WORKERS_MAX`/`AV_STAGE_BUFFER_MB` before a large `add`.
- `av --output json daemon status` gained `peak_rss_mb` next to `rss_mb`.
- `av --output json test --lowmem` gained a `lowmem` object (per-file counts and peak RSS).
- Server: every `limit` query parameter has a maximum (`422` above it — commits 500, runs
  1000, refs 5000, most lists 500 or 2000); the formerly whole-table lists (`/api/tasks`,
  `/api/plans`, `/api/webhooks`, `/api/users`, …) page at 500 by default with `offset`;
  `/api/refs` pages at 1000 (ordered by name) — the SDK/CLI walk pages for you.
  `POST /api/objects/{hash}` returns `413` when the operator set `AV_MAX_UPLOAD_BYTES`
  (default unlimited); `VaultClient.upload_object` reports it and returns `False`, and the
  commit stays queued in `.av/pending_push` like any other failed push.
- `GET /api/metrics` exposes `av_process_rss_bytes` and `av_process_peak_rss_bytes`.

## Research toolkit (V1.8.0)

Additive only: no new exit code, every failure is `validation` (15) with a `pip install
aether-vault[<extra>]` hint when an optional library is missing. Each command's envelope carries
its result under `data`; `--record`/`--commit` add `data.committed` (the commit hash) and
`data.recorded_metrics` (the `physics.*` / `quant.*` / `sim.*` metrics written), which
`av policy set` can gate on.

- General: `av inspect`, `av diff --content`, `av units`, `av sweep`, `av compare`, `av card`,
  `av repro`, `av migrate`, `av hardware` (see `docs/guide/research-toolkit.md`, `docs/getting-started/new-machine.md`).
- Domain heads, one pip extra each: `av aero`, `av physics`, `av math`, `av quant`. Options are
  `--flags` on the verb; there is no third level.
- SDK: `Repo.sweep_create/sweep_run/card/repro_check/quant_metrics/quant_backtest` and
  `av_sdk.repro.capture/restore`.

## What v1.10.0 added for loops

- **A record of what the agent did.** Every mutating command and SDK call appends to `.av/actions.jsonl` (`AV_ACTION_LOG=0`
  disables it) and `av run finish` publishes the log; the `action_log_object` field of the finish envelope names it.
  `av replay-actions` re-runs a log.
- **Brakes that act on their own.** `av budget consume --auto-stop` stops queued tasks and running runs when the budget is
  spent (the envelope lists `stopped_runs`); `av incident rollback --all` freezes, rolls back the improver, the model ref and
  the policy pack in one call.
- **The registry decides promotions.** `av improver promote` defers to `POST /api/improvers/{id}/promote`; the decisions are
  at `GET /api/improver-promotions`. A denial is exit 19 (`review_required`) or 16 (`policy_denied`).
- **Search what was learned.** `av lessons search` and `av strategy search` look across runs.
- **Plan limits.** A tenant whose plan lacks a feature gets HTTP 403 `entitlement_denied`, which the CLI reports as exit 20
  (`scope_denied`) with the plan named; `av tenant entitlements show acme` prints the plan.
- **Signed and encrypted archives.** `registry export` signs its manifest (`signed` in the summary) and `restore` refuses an
  unsigned archive unless `--allow-unsigned`; `admin backup create --encrypt` reports `encrypted`, `verify` reports `signature`.
- **Tamper evidence for the audit log.** `av audit anchor FILE` saves the chain head; `av audit verify --anchors FILE`
  detects a rewrite before it.

## Where to go next

- `docs/guide/research-toolkit.md` — the research commands with worked examples.
- `docs/getting-started/new-machine.md` — moving the checkout, Claude memory and tools to a new PC.

- `docs/agents/contracts.md` — every published JSON schema and the stability policy.
- `docs/agents/rsi-operator-guide.md` — the RSI control plane's continuous operator+agent path.
- `docs/guide/avattributes.md` — per-path staging directives (`no-chunk`, `chunk`, `no-layer-split`).
- `docs/getting-started/first-repo.md` — the full operator+agent walkthrough this page is the quick-reference for.
- `AGENTS.md` — guidance for agents *contributing to this repo's own source*, not for
  agents *using* Aether-Vault as a dependency (this page is the latter).

## AV Driver for agents

Agents read data by [address](../driver/addresses.md) without a mount, or mount with their own token and rules
([agents and access](../driver/agents-and-access.md)). Exit codes 28 and 29 belong to the Driver.
