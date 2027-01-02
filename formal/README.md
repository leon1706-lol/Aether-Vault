# formal/ — Lean 4 specifications

Machine-checked models of Aether-Vault's pure decision logic (Lean 4.35 + Mathlib v4.35.0). Each spec states
properties as theorems, and `GenCases.lean` runs the same model on seeded inputs into `tests/formal_cases/<target>.json`.
`tests/test_formal_differential_*.py` then run the real Python on those cases, so model and code cannot drift apart
silently (`tests/test_formal_cases_drift.py` fails when a spec changes without `av prove --regen-cases`).

## Setup

Install elan into an isolated home so it never shadows another Lean (e.g. QuantConnect's `lean` CLI):

    set AV_ELAN_HOME=C:/path/to/av-lean-tools/elan     # elan home; its bin/ stays off the global PATH
    av prove                      # builds the library (uses $ELAN_HOME/bin/lake)
    av prove --regen-cases        # also rewrites tests/formal_cases/
    av prove --check-sorry        # no Lean needed

`python scripts/check_axioms.py` fails if any theorem depends on an axiom beyond propext, Classical.choice, Quot.sound.
`python scripts/mutation_check.py` mutates the Python and requires the differential tests to catch it.

## Method

Models use `List Char`, not `String`, because String operations are unreliable in Lean 4.35. Hash functions are abstract:
AuditChain and CasObject assume injectivity (`hinj`) and freshness (`hfresh`) hypotheses. Findings are theorems:
`truncation_undetected` (an audit export alone cannot reveal removed trailing rows) and the Pointer fix
(bad hash / negative size rejected).

## Scope

In: gates (policy/freeze/review/budget/authorize), exit codes, stage worker caps, ref names, env quoting, update check,
rate limit, merge + merge base, ignore rules, `.avh` handoff, sync rows, pointer, CAS object, signing canonical form,
attributes, semdiff, daemon protocol, rev-parse, GC mark. Out: I/O, network, numerical libraries, the server's SQL.

## Index

| Spec | Python it models |
|---|---|
| PolicyGate / FreezeGate / ReviewGate | `policy_gate.py`, `freeze_gate.py`, `review_gate.py` |
| Budget, Authorize, ExitCodes | `budget` rules, `authz`, `core` exit codes |
| StageWorkers | `stage_math.py` |
| RefNames, RevParse | `refs.py`, `revparse.py` |
| EnvQuoting, UpdateCheck, RateLimit | env snapshot quoting, update check, rate limiter |
| Merge, MergeBase | three-way merge, merge-base |
| IgnoreRules, Attributes | `.avignore`, `.avattributes` |
| AuditChain, CasObject, SigningCanonical, Pointer | audit chain, object store, signing, `pointer.py` |
| Semdiff, DaemonProtocol, GcMark | `semdiff.py`, daemon framing, `gc_mark.py` |
| Handoff, SyncRows | `handoff.py`, `sync.py` |
| Sweeps, SandboxNames, MaskConfig | `sweeps.py`, sandbox drivers/manifest, `sso_crypto.py`/`sso_common.py` |
| MachineRemap, LeanInventory | `machine.py`, `hardware.py`, `domains/maths.py` |
| QuantStats, Physics, Aero, Real | `domains/quant.py`, `physics.py`, `aero.py`; headline results over ℝ |
| Cdc | C++ `CdcCutter` (`src/core.cpp`), differential through `aether_core` |
| DriverReadPlan, DriverSnapshot, DriverServe, DriverPaths, DriverLifecycle, DriverIpcAuth, DriverConfig, DriverCapability, DriverRetry, DriverConnections, DriverBandwidth, DriverAdmission, DriverCoalesce, DriverEvict, DriverGrants, DriverBlocks, DriverVerifyLevel, DriverIndexRebuild, DriverJobExpiry, DriverHotCopy, DriverReadahead, DriverPinned, DriverUnmount, DriverOverlay, DriverJournal, GgufLayout, DriverTensorView, DriverTune, DriverCpuPlan, ObjectCodec, DriverHistory, DriverReceipt, DriverCheckpoint, DriverReplay, DriverRestorePoint, DriverSafeMode, DriverRepair, DriverRing, DriverGpuBatch, DriverSwap, DriverSave, DriverShare, DriverLayout, DriverUrl, DriverGuarantee, DriverDiffTree, DriverProvenance, DriverHint, DriverAgent, DriverArchive, DriverSeal, DriverWorkload, DriverPolicy, DriverPairing, DriverPeer, DriverFabric, DriverWriteback, DriverLake, DriverKernel, DriverLazyBlocks, DriverQuiet, DriverRefresh, DriverFastPath | AV Driver rules `av_driver/rules/*.py` and `av_sdk.storage.cover_problem`: read planning, exact piece cover, serve-only-verified, safe name lookup, lifecycle and off switch, IPC replay guard, bounded retrying, parallel ranges of a large object, rate limit, transfer admission, shared transfers, cache eviction, cache grants, checksum lists, verification level, index rebuild, job protection, hot copies, read-ahead, pinned commit, unmount, overlay view and commit gate, journal recovery, GGUF pieces (Python and C++), tensor ranges inside a model file, tuning choices, worker and processor plan, byte-lane grouping and the compressed-object header, all-versions folder names, served ranges of a receipt, what a checkpoint folder commits, what is fetched ahead from earlier runs, which restore points are kept, safe mode and the watchdog, self-repair, GPU staging buffers are never reused while a copy is in flight, small tensors packed into one transfer never overlap, a version switch on the card never leaves a usable mix, a checkpoint saved from the card holds the values of one moment, shared card memory is freed only when no program uses it, every file of an app layout has its own safe place, Addresses, Guarantee modes, Difference mounts, Provenance, Reading patterns, Agent access rules, Archive folders, Sealed jobs, Cluster workloads, Company rules, Pairing codes, Peer sharing, Cache fabric, write-back: moved branches, groups, unsent data, data folders: pinned versions, conditional writes, the kernel path: only finished files, same bytes, a lazily copied file reads like a full copy, quiet mode only lowers limits, a refresh fetches exactly the pieces that differ, the compiled read path serves only the bytes of the file (Python and C++) |

## Inventory

`formal/inventory.json` classifies every top-level function outside `cmd_*.py` as `spec:<Target>` or
`excluded:<reason>`; `python scripts/formal_inventory.py` (run by `tests/test_formal_inventory.py`) fails on a missing
or stale entry, an unknown Lean file or reason, or any `backlog`. Reasons: `io`, `crypto-primitive`, `third-party`,
`transcendental`, `presentation`, `platform`, and `tested` — a pure function covered by unit/property tests but without a
Lean model yet. `python scripts/formal_inventory.py --draft` pre-classifies new functions by an AST heuristic; review it.

The whole-system specs join the single ones and have no code or cases of their own: `DriverEndToEnd` (every successful read
returns the mounted commit's bytes), `DriverConcurrent` (under every interleaving a piece in use is verified and untouched),
`DriverProgress` (no deadlock, waiting work ends under a fair scheduler), `DriverCrash` (a crash at any step leaves a sound
repository), `DriverIsolation` (non-interference) and `DriverFailClosed` (a failed or missing check gives an error).
