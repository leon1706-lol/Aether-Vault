<p align="center"><img src="development/logo.png" width="220" alt="Aether-Vault logo"></p>

<h1 align="center">Aether-Vault</h1>

<p align="center">
  <strong>The version-control layer built for continuous & autonomous AI training.</strong>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/python-3.10%2B-FF8C00?style=flat-square&labelColor=1A1A1A&logo=python&logoColor=white" alt="Python 3.10+">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-PolyForm%20NC-0097E8?style=flat-square&labelColor=1A1A1A" alt="PolyForm Noncommercial"></a>
  <img src="https://img.shields.io/endpoint?url=https%3A%2F%2Fleon1706-lol.github.io%2FAether-Vault%2Fbadges%2Ftests.json&style=flat-square&labelColor=1A1A1A" alt="Tests">
  <img src="https://img.shields.io/pypi/v/aether-vault?style=flat-square&labelColor=1A1A1A&label=pypi&logo=pypi&logoColor=white&color=FF8C00" alt="PyPI">
  <img src="https://img.shields.io/badge/docker-ghcr.io%2Faether--vault--engine-2496ED?style=flat-square&labelColor=1A1A1A&logo=docker&logoColor=white" alt="Docker">
</p>

<p align="center">
  <a href="https://github.com/leon1706-lol/Aether-Vault/actions/workflows/tests.yml"><img src="https://github.com/leon1706-lol/Aether-Vault/actions/workflows/tests.yml/badge.svg?branch=master" alt="Tests workflow"></a>
  <a href="https://github.com/leon1706-lol/Aether-Vault/actions/workflows/codeql.yml"><img src="https://github.com/leon1706-lol/Aether-Vault/actions/workflows/codeql.yml/badge.svg?branch=master" alt="CodeQL"></a>
  <a href="https://github.com/leon1706-lol/Aether-Vault/actions/workflows/security.yml"><img src="https://github.com/leon1706-lol/Aether-Vault/actions/workflows/security.yml/badge.svg?branch=master" alt="Security"></a>
  <a href="https://github.com/leon1706-lol/Aether-Vault/actions/workflows/formal.yml"><img src="https://github.com/leon1706-lol/Aether-Vault/actions/workflows/formal.yml/badge.svg?branch=master" alt="Formal proofs"></a>
  <a href="https://github.com/leon1706-lol/Aether-Vault/actions/workflows/fuzz.yml"><img src="https://github.com/leon1706-lol/Aether-Vault/actions/workflows/fuzz.yml/badge.svg?branch=master" alt="Fuzz"></a>
  <a href="https://leon1706-lol.github.io/Aether-Vault/coverage/"><img src="https://img.shields.io/endpoint?url=https%3A%2F%2Fleon1706-lol.github.io%2FAether-Vault%2Fbadges%2Fcoverage.json&style=flat-square&labelColor=1A1A1A" alt="Coverage"></a>
  <a href="https://scorecard.dev/viewer/?uri=github.com/leon1706-lol/Aether-Vault"><img src="https://api.scorecard.dev/projects/github.com/leon1706-lol/Aether-Vault/badge?style=flat-square&labelColor=1A1A1A" alt="OpenSSF Scorecard"></a>
  <!-- AV:BESTPRACTICES <ID> -->
  <a href="https://leon1706-lol.github.io/Aether-Vault/"><img src="https://img.shields.io/badge/docs-mkdocs-526CFE?style=flat-square&labelColor=1A1A1A&logo=materialformkdocs&logoColor=white" alt="Docs"></a>
  <img src="https://img.shields.io/pypi/pyversions/aether-vault?style=flat-square&labelColor=1A1A1A" alt="Python versions">
  <a href="formal/"><img src="https://img.shields.io/badge/proofs-Lean%204-4B5563?style=flat-square&labelColor=1A1A1A" alt="Lean 4 proofs"></a>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/C%2B%2B17-4B5563?style=flat-square&labelColor=1A1A1A&logo=cplusplus&logoColor=white" alt="C++17">
  <img src="https://img.shields.io/badge/pybind11-4B5563?style=flat-square&labelColor=1A1A1A" alt="pybind11">
  <img src="https://img.shields.io/badge/Click-4B5563?style=flat-square&labelColor=1A1A1A" alt="Click">
  <img src="https://img.shields.io/badge/FastAPI-4B5563?style=flat-square&labelColor=1A1A1A&logo=fastapi&logoColor=white" alt="FastAPI">
  <img src="https://img.shields.io/badge/Next.js-4B5563?style=flat-square&labelColor=1A1A1A&logo=nextdotjs&logoColor=white" alt="Next.js">
  <img src="https://img.shields.io/badge/PostgreSQL-4B5563?style=flat-square&labelColor=1A1A1A&logo=postgresql&logoColor=white" alt="PostgreSQL">
  <img src="https://img.shields.io/badge/RedisBloom-4B5563?style=flat-square&labelColor=1A1A1A&logo=redis&logoColor=white" alt="RedisBloom">
  <img src="https://img.shields.io/badge/GitHub%20Actions-4B5563?style=flat-square&labelColor=1A1A1A&logo=githubactions&logoColor=white" alt="GitHub Actions">
  <img src="https://img.shields.io/badge/Alembic-4B5563?style=flat-square&labelColor=1A1A1A" alt="Alembic">
  <img src="https://img.shields.io/badge/Lean%204-4B5563?style=flat-square&labelColor=1A1A1A" alt="Lean 4">
  <img src="https://img.shields.io/badge/Hypothesis-4B5563?style=flat-square&labelColor=1A1A1A" alt="Hypothesis">
  <img src="https://img.shields.io/badge/Material%20for%20MkDocs-4B5563?style=flat-square&labelColor=1A1A1A&logo=materialformkdocs&logoColor=white" alt="Material for MkDocs">
</p>

Aether-Vault is not git for big files. It is version control purpose-built for machine-learning work: **code + weights + datasets** in one atomic commit that checks out identically on any machine. Throughput comes from a **C++17 core** that hashes multi-gigabyte files in parallel and splits safetensors into per-layer shards. Storage is **deduplicated by construction** — identical layers across fine-tune epochs and identical chunks across saves store once, locally and on the registry alike. The **FastAPI registry** serves any number of independent projects from a single Dockerized engine, backed by **PostgreSQL** Merkle trees and **RedisBloom** O(1) existence checks. Agents are first-class operators: stable **JSON envelopes**, a single-writer **Python SDK**, resumable **event streams**, and **.avh v2 context memory** so the next agent inherits intent without API calls. Start at [AGENTS.md](AGENTS.md). The pure decision logic (merge, policy and review gates, authorization, ignore rules, chunking, the audit chain and more) is specified in **Lean 4** and checked against the real Python and C++ on every test run; the documentation site is at <https://leon1706-lol.github.io/Aether-Vault/>.

<!-- AV:STATUS_START -->
| | |
|---|---|
| Test files | <!--fact:tests.files-->161<!--/fact--> (counts and coverage: the badges above, fed by CI) |
| Formal specs / theorems | <!--fact:formal.specs-->35<!--/fact--> / <!--fact:formal.theorems-->319<!--/fact--> (Lean 4, [`formal/`](formal/README.md)) |
| Fuzz targets | <!--fact:fuzz.targets-->17<!--/fact--> (Python) plus C++ libFuzzer harnesses |
| Benchmarks | <!--fact:benchmarks.count-->9<!--/fact--> against Git LFS, DVC and MLflow ([`BENCHMARKS.md`](development/BENCHMARKS.md)) |
| CLI commands / exit codes | <!--fact:cli.commands-->263<!--/fact--> / <!--fact:exit_codes.count-->13<!--/fact--> |
| Published JSON schemas | <!--fact:schemas.count-->16<!--/fact--> |
<!-- AV:STATUS_END -->

Computed from the repository by `scripts/docs_facts.py` (a test fails if a value goes stale).

## Quickstart

```bash
pip install aether-vault                      # CLI + registry server + plugins
av init --mode local --yes --no-repl          # a repository, anonymous local mode
av add train.py model.safetensors             # stage code and weights together
av commit -m "baseline" --metric val_loss=0.034   # one atomic commit; offline-safe
av push                                       # drain to the registry (queues if unreachable)
```

The full walkthrough is in [`docs/getting-started/first-repo.md`](docs/getting-started/first-repo.md); everything is also on the
[documentation site](https://leon1706-lol.github.io/Aether-Vault/).

## Known Limitations

- **Perf #4 (no-op status/add)** — ~1x slower than Git LFS at interpreter startup. Open finding, tracked in `development/BENCHMARKS.md`.
- **Benchmarks and the full test suite on a small machine need the low-memory runners** — `av benchmark --lowmem` and `python scripts/run_tests_lowmem.py` (V1.6.3) run one benchmark / one test file per fresh subprocess with a free-RAM floor, which is what makes both runnable on this project's own 3.9 GB dev box again; a single combined `av benchmark` or `pytest tests/` process still gets OOM-killed there. `.github/workflows/benchmarks.yml` remains the source of published captures — see [`benchmarks/README.md`](benchmarks/README.md). See [Low-memory mode](#low-memory-mode) for every knob.
- **Not yet exercised against real infrastructure** — a real Kubernetes HA drill and a live run against an external identity provider (SSO/SCIM) are on `todo.md`'s future-testing list; everything else is covered by the drills and suites below.

## Table of Contents

- [Quickstart](#quickstart)
- [Download](#download)
- [Getting Started](#getting-started)
- [Requirements](#requirements)
- [Architecture](#architecture)
- [Module Documentation](#module-documentation)
- [Development Documentation](#development-documentation)
- [Open Source Files](#open-source-files)
- [Framework Plugins](#framework-plugins)
- [Integrations](#integrations)
- [Benchmark Comparison](#benchmark-comparison)
- [Documentation Site](#documentation-site)
- [Formal Verification](#formal-verification)
- [Test Suite](#test-suite)
- [Low-memory mode](#low-memory-mode)
- [For Agents (SDK, JSON, events, .avh)](#for-agents-sdk-json-events-avh)
- [CLI Reference](#cli-reference)
  - [`av init`](#av-init)
  - [`av auth`](#av-auth)
  - [`av update`](#av-update)
  - [`av help`](#av-help)
  - [`av status`](#av-status)
  - [`av config`](#av-config)
  - [`av add`](#av-add)
  - [`av file`](#av-file)
  - [`av unstage`](#av-unstage)
  - [`av rm`](#av-rm)
  - [`av commit`](#av-commit)
  - [`av push`](#av-push)
  - [`av clone`](#av-clone)
  - [`av pull`](#av-pull)
  - [`av log`](#av-log)
  - [`av branch` / `av checkout`](#av-branch--av-checkout)
  - [`av merge`](#av-merge)
  - [`av fetch`](#av-fetch)
  - [`av diff`](#av-diff)
  - [`av run`](#av-run)
  - [`av context`](#av-context)
  - [`av policy` / `av promote`](#av-policy--av-promote)
  - [`av env`](#av-env)
  - [`av watch`](#av-watch)
  - [`av registry`](#av-registry)
  - [`av webhooks`](#av-webhooks)
  - [`av audit`](#av-audit)
  - [`av stash`](#av-stash)
  - [`av webui`](#av-webui)
  - [`av list-meta`](#av-list-meta)
  - [`av graph`](#av-graph)
  - [`av handoff`](#av-handoff)
  - [`av gc`](#av-gc)
  - [`av doctor`](#av-doctor)
  - [`av test`](#av-test)
  - [`av prove`](#av-prove)
  - [`av benchmark`](#av-benchmark)
  - [`av daemon`](#av-daemon)
  - [Research toolkit](#research-toolkit)
  - [Machine migration and hardware](#machine-migration-and-hardware)
- [Release Process](#release-process)
- [Roadmap](#roadmap)
- [Enterprise Roadmap](#enterprise-roadmap-commercial-variant)

---

## Download

```bash
pip install aether-vault                # CLI + registry server + plugins
docker pull ghcr.io/leon1706-lol/aether-vault-engine:latest   # the engine image (registry + dashboard)
docker pull 12leon/aether-vault-engine:latest                 # the same image on Docker Hub
```

## Getting Started

```bash
pip install aether-vault
av init                                  # pick Local or Enterprise; opens the interactive shell
av add train.py model.safetensors
av commit -m "first commit" \
  --metric val_loss=0.034 --metric sharpe=2.45
av push
exit
```

Every command also works as a one-off from outside the shell — `av status` in a regular terminal behaves identically. The shell entered by `av init` (or bare `av` in an initialized repo) is a convenience layer, not a different mode of operation.

## Requirements

| Requirement | Notes |
|---|---|
| **Python ≥ 3.10** | For the `av` CLI |
| **Docker & Docker Compose** | Only needed for Local mode's registry/Web UI — `av init` detects and walks you through it |
| **C++ Build Tools + CMake** | Only if `pip` falls back to building from source (no prebuilt wheel for your platform/Python version) — most users never hit this |

For development installs (editable mode):

```bash
git clone https://github.com/leon1706/aether-vault
cd aether-vault
pip install -e .[dev]
```

## Architecture

Split into two focused diagrams — what happens on your machine, and how it talks to the network:

#### Local CLI Architecture

```mermaid
graph TD
    Plugins("av_plugins<br>(Lightning · Transformers · vanilla PyTorch callbacks)")
    CLI("av_cli<br>(init · add · status · commit · branch · checkout · merge · log ·<br>clone · pull · fetch · push · gc · auth · webui · doctor · config · list-meta ·<br>graph · handoff · test · benchmark · daemon · update · file · unstage · stash ·<br>import-lightning · import-mlflow · import-pytorch · import-transformers · diff · context ·<br>research toolkit (inspect · units · sweep · compare · card · repro · migrate · hardware · aero · physics · math · quant) ·<br>run · env/replay · policy · promote · watch · registry · webhooks · audit ·<br>improver · canary · freeze · incident · eval · task · plan · budget ·<br>scheduler · review · critique · lineage · search · strategy · lessons ·<br>blackboard · sandbox · replay-actions · tools)")
    CPP("aether_core (C++)<br>(Splits Safetensors & CDC-Chunks Checkpoints,<br>Hashes & Chunks in Parallel — shared thread pool,<br>AV_THREADS/--threads)")
    LocalDAG(".av/<br>(Commits · Branch Refs · Merkle Index · LFS Pointers)")
    PendingQ("pending_push queue<br>(.av/pending_push — offline-resilient commits)")
    WebUI("Web UI<br>(Dashboard · Commits · Branches · Metrics · Storage ·<br>Weight Diff · Projects Tabs · localhost:3000)")
    Vault("Obsidian Vault<br>(av graph · av handoff → Markdown notes)")
    Benchmarks("development/BENCHMARKS.md<br>(av benchmark vs Git LFS · DVC · MLflow)")
    Session("Interactive Session<br>(av init / bare av → av status, av commit, ... · exit/quit)")
    Daemon("av daemon<br>(opt-in warm process — add/status/commit,<br>Unix socket / named pipe, HMAC-token auth)")

    Plugins -- "Drives in-process (add/commit/push)" --> CLI
    CLI -- "1. Reads & Hashes Files" --> CPP
    CLI -- "2,3,7,10. Stages/Reconstructs Files,<br>Repairs State (doctor --fix), Shelves Changes (stash)" --> LocalDAG
    CLI -- "4,7. Queues Commit if Unreachable,<br>Repairs Pending State (doctor --fix)" --> PendingQ
    CLI -- "5. Starts Container & Opens Browser" --> WebUI
    CLI -- "6. Generates Code Graph / Handoff Snapshot" --> Vault
    CLI -- "8. Benchmarks Against Competitor Tools" --> Benchmarks
    CLI -- "9. Opens Local/Enterprise Session After Init/Reconnect" --> Session
    CLI -- "11. add/status/commit: launcher hands off to a warm<br>process if one is running (opt-in); falls back silently" --> Daemon
```

#### Sync, Remote Registry & Release Pipeline

```mermaid
graph TD
    CLI("av_cli")
    PendingQ("pending_push queue")
    WebUI("Web UI<br>(localhost:3000)")

    subgraph Remote [Dockerized Remote Registry]
        FastAPI("FastAPI Server<br>(Upload/Download · Commit & Ref Sync ·<br>Dashboard API · Admin GC ·<br>Optional Token Gate — av auth)")
        Redis("RedisBloom Cache<br>(O(1) Existence Checks)")
        DB("PostgreSQL<br>(Merkle Trees · Project-Scoped Branches · Metrics)")
        Storage("Persistent Volume<br>(Deduplicated Model & Dataset Chunks)")

        FastAPI -- "Checks if Object Exists" --> Redis
        FastAPI -- "Writes Trees & Commits" --> DB
        FastAPI -- "Streams Large Chunks,<br>Mark-and-Sweep Sweep" --> Storage
    end

    CLI -- "Push: Uploads Objects, Trees & Refs<br>(+ Bearer Token if Protected)" --> FastAPI
    CLI -- "Checkout: Downloads Missing Objects" --> FastAPI
    CLI -- "Clone/Pull: Discovers Projects, Fetches<br>History & Materializes Working Copies" --> FastAPI
    CLI -- "fetch: Downloads Objects/Layers for<br>One Path Without Touching the Working Tree" --> FastAPI
    CLI -- "gc: Triggers Remote Garbage Collection" --> FastAPI
    CLI -- "RSI Control Plane: Improver/Change-Set/Canary/Freeze/Eval/<br>Budget/Review/Sandbox/Policy-Pack — all server-authoritative,<br>scoped-token enforced" --> FastAPI
    PendingQ -- "Retried by av push" --> FastAPI
    WebUI -- "Fetches Commits, Refs, Metrics & Per-Layer Hashes<br>(TokenGate Prompts if 401)" --> FastAPI

    PyPI("PyPI<br>(pip install aether-vault · release.yml on git tag push)")
    GHCR("GHCR<br>(aether-vault-engine image ·<br>:latest on tag push · :edge on every push to master<br>+ legacy server/webui alias tags, one transition cycle)")
    CLI -- "update: Checks Latest Version (av init / av update)" --> PyPI
    CLI -- "update --docker: Pulls Latest Image & Restarts Local Backend" --> GHCR
```

> The "Local CLI Architecture" diagram represents **any number** of independent `av init` repos on the same (or different) machines — they all default to sharing the one Dockerized registry. Each repo gets its own `project_id`, so the registry's commits/branches stay attributable per project even though the object store is intentionally deduplicated across all of them. Use `av config --remote-url` to point a repo at a different registry instead.

For the full subsystem contracts (staging, commit, sync, merge, restore, GC, auth, transport, webui, plugins, release), see [`development/architecture.md`](development/architecture.md).

---

## Module Documentation

Every package below has its own README with the full detail on what it owns
and how it's wired in, this table is the index.

| Module | What it owns | Docs |
|---|---|---|
| `python/` | All Aether-Vault Python packages: CLI, registry server, plugins | [README](python/README.md) |
| `python/av_cli/` | The `av` CLI: commands, local DAG/CAS, sync, merge, log, chunking, signing, doctor | [README](python/av_cli/README.md) |
| `python/av_server/` | FastAPI CAS registry (PostgreSQL + RedisBloom) | [README](python/av_server/README.md) |
| `python/av_plugins/` | Lightning / Transformers / MLflow / vanilla PyTorch auto-commit callbacks | [README](python/av_plugins/README.md) |
| `src/` | C++17 performance core (`aether_core`): hashing, safetensors split, CDC chunker | [README](src/README.md) |
| `tests/` | 2,955-test suite across 161 files (CLI, core, server, plugins, RSI control plane) | [README](tests/README.md) |
| `webui/` | Next.js dashboard incl. Weight Diff, Playwright E2E | [README](webui/README.md) |
| `benchmarks/` | Nine cross-tool benchmarks vs Git LFS / DVC / MLflow | [README](benchmarks/README.md) |
| `scripts/` | Checkout-local developer utilities | [README](scripts/README.md) |
| `docker/` | Runtime assets of the consolidated engine image | [README](docker/README.md) |
| `docs/` | Operator/agent guides, contracts, DR, SLA/SLO, runbooks — indexed by topic | [README](docs/README.md) |

---

## Development Documentation

| Document | What it is |
|---|---|
| [`architecture.md`](development/architecture.md) | What the system **is**: one contract section per subsystem, system/tech-stack diagrams, testing map |
| [`infrastructure.md`](development/infrastructure.md) | How to **run** it: Docker compose stack, env vars, Protected mode, migrations, releases, SQL |
| [`threat-model.md`](development/threat-model.md) | Assets, actors, trust boundaries, threat→mitigation→residual-risk table |
| [`CHANGELOG.md`](development/CHANGELOG.md) | Full build-phase history: what was built, when, and why |
| [`Probleme.md`](development/Probleme.md) | Audit log of correctness, performance and security findings with severity ratings |
| [`MEMORY.md`](development/MEMORY.md) | The memory envelope: how to measure it (`scripts/rss_scoreboard.py`), per-scenario budgets with the V1.6.2→V1.6.3 before/after numbers, the staging-peak derivation, and every low-memory knob |
| [`todo.md`](todo.md) | **Owner's planning canvas** — the current objective(s) and personal notes for the next AI agent to pick up; not a generated backlog, expect it to be rewritten as priorities change |
| [`VERSIONING.md`](VERSIONING.md) | SemVer per compatibility surface, deprecation policy, release runbook |
| [`SECURITY.md`](SECURITY.md) | Threat model, signing trust chain, reporting process |

---

## Open Source Files

| File | Purpose |
|---|---|
| [`CONTRIBUTING.md`](CONTRIBUTING.md) | Dev setup, manual-debugging-first workflow, code conventions, PR checklist |
| [`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md) | Community standards |
| [`LICENSE`](LICENSE) | PolyForm Noncommercial License 1.0.0 |
| [`SECURITY.md`](SECURITY.md) | Threat model, signing trust chain, reporting process |
| [`VERSIONING.md`](VERSIONING.md) | SemVer per compatibility surface, deprecation policy, release runbook |

---

## Framework Plugins

Native callbacks for PyTorch Lightning and HuggingFace Transformers that auto-commit checkpoints during training, plus a checkpointer for vanilla PyTorch (no framework):

```bash
pip install aether-vault[lightning]      # PyTorch Lightning
pip install aether-vault[transformers]   # HuggingFace Transformers
pip install aether-vault[pytorch]        # vanilla PyTorch
```

```python
# PyTorch Lightning
from av_plugins.lightning import AetherVaultCallback
trainer = Trainer(callbacks=[AetherVaultCallback(tag="experiment-1", dataset_paths="data/train.parquet")])

# HuggingFace Transformers
from av_plugins.transformers import AetherVaultTrainerCallback
trainer = Trainer(..., callbacks=[AetherVaultTrainerCallback(tag="experiment-1", dataset_paths="data/train.csv")])

# Vanilla PyTorch -- no framework callback to hook, so this is an object your own loop
# calls explicitly instead of a framework-injected callback:
from av_plugins.pytorch import AetherVaultCheckpointer
with AetherVaultCheckpointer("checkpoints/", tag="experiment-1", dataset_paths="data/train.pt") as ckpt:
    for epoch in range(n_epochs):
        train_one_epoch(...)
        ckpt.save(model, epoch=epoch, optimizer=optimizer, metrics={"val_loss": val_loss})
```

Each callback commits with the current step/epoch as the message and numeric metrics attached via `--metric`, flushing a final `av push` at the end of training. `dataset_paths` is staged once at training start, tagged `dataset` for lineage tracking. Re-importing an unchanged checkpoint is a no-op; scoped commits leave your staged files untouched.

To resume from an `AetherVaultCheckpointer` checkpoint:

```python
from av_plugins.pytorch import load_checkpoint, latest_checkpoint
payload = load_checkpoint(latest_checkpoint("checkpoints/"), model=model, optimizer=optimizer)
start_epoch = payload["epoch"] + 1
```

### Importing existing artifacts

```bash
av import-lightning path/to/epoch=12.ckpt --tag backfill
av import-transformers path/to/checkpoint-1000 --tag backfill
av import-mlflow <run_id> --tag backfill   # requires: pip install aether-vault[mlflow]
av import-pytorch path/to/epoch12.pt --tag backfill
```

---

## Integrations

[HOL Guard](https://github.com/hashgraph-online/hol-guard) — an open-source runtime guard that reviews risky shell commands before an AI coding agent runs them — ships a native `command.aether-vault` extension covering `av commit`, `av push`, `av gc`, `av checkout --force`, `av promote`, `av stash drop`, and `av audit prune`; everything read-only (`status`, `diff`, `list-meta`, ...) stays quiet. It's external/opt-in on Guard's side and needs no changes here — enable it from Guard's Protection Center once the [pull request](https://github.com/hashgraph-online/hol-guard/pull/2935) lands.

---

## Benchmark Comparison

`av benchmark` runs 9 reproducible benchmarks against **Git LFS**, **DVC**, and **MLflow**. Every number is measured from a real subprocess or HTTP call — tools that cannot run a benchmark are shown as `not installed`/N/A, never guessed.

| # | Benchmark | vs. best competitor | Notes |
|---|---|---|---|
| 1 | Hashing Throughput at Scale | ~2–3x faster than Git LFS, up to 17x faster than DVC | fastest at every size tested (10–200 MB) |
| 2 | Safetensors Layer-Dedup | **63% smaller** | 47 MB vs. 126 MB after 6 fine-tune commits |
| 3 | Commit + Push Latency | push ~14% faster · commit ~4.4x slower vs. DVC (was ~10.5x pre-V1.5.0) | av uploads during commit; DVC defers to a separate push — V1.5.0 closed most of the gap (import-graph + threading fixes), not fully eliminated it |
| 4 | No-Op `status`/`add` | ~1x slower than Git LFS | open finding — interpreter/import startup cost |
| 5 | Cold Clone / First Pull | ~3.6x faster than Git LFS, ~2.2x faster than DVC | fresh checkout of a project someone else already pushed |
| 6 | Partial-Checkpoint Fetch | unique capability (38 ms) | only tool that can fetch a single layer instead of the whole file |
| 7 | Storage Footprint Curve | **63% smaller**, gap widens every commit | same dedup advantage as #2, sustained over time |
| 8 | Concurrent Push Throughput | Aether-only (7.6s / 8 pushes) | no competitor has a comparable concurrent-server primitive |
| 9 | Garbage Collection Throughput | Aether-only (13.7s / 20 objects) | no competitor has a comparable server-side GC primitive |

For full methodology, every raw number, and the rating legend, see [`development/BENCHMARKS.md`](development/BENCHMARKS.md) (product default: native launcher + auto-spawned daemon) and its cold-path counterpart, `development/BENCHMARKS-cold.md` (`--no-daemon`). Both are captured by `.github/workflows/benchmarks.yml` on a weekly schedule (also runnable on demand) rather than committed from a maintainer's own machine — see [`benchmarks/README.md`](benchmarks/README.md#where-a-real-capture-actually-runs-v161) for where to download a fresh capture.

---

## Documentation Site

The MkDocs Material site at <https://leon1706-lol.github.io/Aether-Vault/> is built from [`docs/`](docs/README.md) on every green `master` run: guides, the agent contracts, the operator runbooks and generated reference pages (CLI, exit codes, JSON schemas, HTTP API, SDK, plugins, environment variables, the theorem index). Preview locally with `python scripts/build_docs.py && mkdocs serve`.

---

## Formal Verification

The pure decision logic is modeled in Lean 4 (+ Mathlib) under [`formal/`](formal/README.md): <!--fact:formal.specs-->35<!--/fact--> specs with <!--fact:formal.theorems-->319<!--/fact--> theorems, a function inventory that classifies every top-level function as modeled or explained, and generated test cases the real Python and C++ run against. `av prove` builds the specs; `av test --formal` runs the differential, drift, no-`sorry` and inventory tests without Lean. The matrix of what covers what is [`development/verification.md`](development/verification.md).

---

## Test Suite

The full suite (`av test` or `pytest tests/ -q`) runs 2,955 tests across 161 files covering the CLI, C++ bindings, live registry server, plugins, webui logic, and the RSI control plane. A plain `av test` (no `-k`, no selection flag) keeps this row's counts and `tests/README.md`'s opening line in sync with the real result and refreshes the computed facts; the test and coverage badges are fed by CI and never rewritten locally.

| Test type | What it checks | Run | In CI |
|---|---|---|---|
| Unit and integration | CLI, SDK, server, plugins, C++ core | `av test` | `test`, `test-linux`, `plugin-tests`, `server-tests` |
| Contract | envelopes, schemas, exit codes, no human text in JSON mode | `pytest tests/test_contract_matrix.py` | `contract-matrix` |
| Property (hypothesis) | invariants over generated inputs | `av test --properties` | `test-linux` (`HYPOTHESIS_PROFILE=ci`) |
| Stateful | randomized command sequences against a model | `pytest tests/test_stateful_repo.py` | `test-linux` |
| Fuzz | parsers and guards on arbitrary bytes | `python fuzz/run_fuzz.py --list` | `fuzz.yml` |
| Mutation and boundary | the tests notice a changed operator | `python scripts/mutation_check.py` | `mutation.yml` |
| Formal differential | real code against the Lean models | `av test --formal` | `formal.yml`, `formal-differential` |
| Sanitizers | the native core under ASan, UBSan, TSan | `AV_SANITIZE=address,undefined pip install -e .` | `cpp-sanitizers` |
| Memory and performance | RSS budgets, benchmarks | `av test --lowmem`, `av benchmark` | `memory-budget`, `benchmarks.yml` |
| Web UI | Vitest unit tests, Playwright end to end | `cd webui && npm test` | `webui-tests`, `webui-e2e` |
| Drills | chaos, HA, disaster recovery, rollback, migrations | `scripts/*_drill.*` | `chaos-drills`, `ha-drill`, `migrations-drill`, `nightly.yml` |
| Repo guards | links, facts, module-has-test, CI map, badges | `av test --meta` | `meta-guards` |
| Clean checkout | tests that secretly depend on ignored files | `scripts/clean_checkout_test.ps1` | local |

```bash
av test                  # full suite
av test -k checkout      # scope to one feature
av test --cov            # with coverage
av test --webui          # + webui/ Vitest suite
av test --speed          # + synthetic speed benchmark
av test --speed --webui  # + webui/ bench suite too
av test --lowmem         # one subprocess per test file, free-RAM floor between them (small machines)
```

---

## Low-memory mode

V1.6.3 made every memory-relevant path bounded and gave each bound a knob. The measured
envelope (before/after, budgets, the derivation) lives in
[`development/MEMORY.md`](development/MEMORY.md); `av doctor --resources` prints the live
picture for the machine you are on and recommends which of these to set. On the reference
3.9 GB dev box: staging peak 160 MB → 97 MB → 33 MB with the first two knobs; a 1 GiB
safetensors `add` peaks at 63 MB regardless of size.

**CLI**

| Knob | Effect |
|---|---|
| `AV_STAGE_WORKERS_MAX=2` | hard cap on parallel staging workers (each can hold one `AV_STAGE_BUFFER_MB` layer buffer); the automatic cap is `(free RAM − AV_STAGE_RESERVE_MB) ÷ (AV_STAGE_BUFFER_MB + 2)` |
| `AV_STAGE_BUFFER_MB=8` | stream any safetensors layer larger than 8 MiB through a temp file instead of RAM (default 32 — a bf16 4096² matrix is exactly 32 MiB) |
| `AV_STAGE_RESERVE_MB=512` | keep more free RAM out of the automatic worker cap (default 256) |
| `AV_NO_DAEMON=1` | no resident daemon at all; `AV_DAEMON_TRIM_SECS=5` trims it sooner instead |

**Registry stack** — every compose file interpolates these from the `.env` next to it (no
overlay file: `av auth set-token`/`av update` always run `docker compose -f <that file>`
and would drop one). A ready-made block for a small machine:

```
AV_ENGINE_ROLE=server            # API only, no Next.js process (WebUI off)
AV_ENGINE_MEM_LIMIT=512M         # container caps (defaults 768M / 256M / 192M)
AV_DB_MEM_LIMIT=192M
AV_REDIS_MEM_LIMIT=128M
AV_PG_SHARED_BUFFERS=32MB        # default 64MB (the postgres image's own default is 128MB)
AV_PG_MAX_CONNECTIONS=40         # with AV_DB_POOL_SIZE=3 / AV_DB_MAX_OVERFLOW=5 below: 2 pools x 8 = 16
AV_DB_POOL_SIZE=3
AV_DB_MAX_OVERFLOW=5
AV_REDIS_MAXMEMORY=64mb          # default 128mb, policy volatile-lru (the Bloom filter key has no TTL and is never evicted)
AV_HEALTHCHECK_INTERVAL=60s      # default 30s; the probe is a bash /dev/tcp GET, no python/node fork
AV_UVICORN_LIMIT_CONCURRENCY=32  # 503 beyond 32 in-flight requests per worker instead of N x 4 MiB upload buffers
AV_WEBUI_NODE_HEAP_MB=192        # V8 old-space cap for the Next.js process (default 256)
```

On Windows the container limits are not what bounds Docker Desktop — its WSL VM (`vmmem`)
is. Put `[wsl2]` / `memory=1200MB` / `swap=1024MB` in `%USERPROFILE%\.wslconfig` and run
`wsl --shutdown` once.

**Running the suite and the benchmarks on such a machine**

```bash
python scripts/run_tests_lowmem.py                   # one pytest subprocess per test file, resumable, free-RAM floor
python scripts/run_tests_lowmem.py --files tests/test_server.py --chunk-size 40
av test --lowmem                                     # same runner; also refreshes the README test badge
av benchmark --lowmem --only hashing_throughput      # one benchmark per fresh process, same report/flags
python scripts/rss_scoreboard.py --out-json out.json --out-md out.md   # measure your own machine
```

---

## For Agents (SDK, JSON, events, .avh)

Aether-Vault is built so autonomous agents are first-class operators. Four stable contracts:

1. **JSON envelopes + exit codes** — `av --output json <cmd>` emits
   `{"ok": true, "data": {…}, "error": null, "meta": {"command": "…"}}`;
   failures set `ok:false` with `error.code` in {not_a_repo, nothing_to_commit,
   auth_failed, unreachable_queued, merge_conflict, validation, policy_denied,
   budget_exhausted, frozen, review_required, scope_denied} and exit codes 10–20 —
   full table in [`docs/agents/for-agents.md`](docs/agents/for-agents.md).
2. **Python SDK** — `from av_sdk import Repo`: add/commit/push/log/diff/runs/context with
   typed `SDKError`; drives the same single-writer path as the CLI.
3. **Event stream + webhooks** — resumable ordered feed:
   `GET /api/events?since=<id>&kinds=commit&wait=25`; signed webhook deliveries
   (`X-AV-Signature: hex(hmac-sha256(secret, body))`), managed via `av webhooks …`.
4. **.avh v2 context memory** — lineage + semantic summary + replay recipe +
   append-only agent notes; the next agent inherits intent and trend without any API calls.

Full details, examples, and the guardrails you should arm: [AGENTS.md](AGENTS.md).

The full narrative walkthrough (init → train under a run → env snapshot → commit → promote
past a policy gate → publish a handoff → the next agent picks it up) lives at
[`docs/getting-started/first-repo.md`](docs/getting-started/first-repo.md); the minimal agent recipe + error/exit-code registry
at [`docs/agents/for-agents.md`](docs/agents/for-agents.md); every published JSON Schema contract at
[`docs/agents/contracts.md`](docs/agents/contracts.md). See [`docs/README.md`](docs/README.md) for the
full index — every command on those pages is tested against the live CLI
(`tests/test_docs_commands.py`), so they can't silently drift from what `av` actually does.

---

## CLI Reference

#### `av init`

Initialize an Aether-Vault repository. Drops you into an interactive session — type commands (still prefixed with `av`) without re-invoking the process; `exit`/`quit`/Ctrl+D leaves. Running bare `av` in an already-initialized repo reconnects without needing `init` again.

Interactive init asks **Anonymous** (no token) or **Protected** (shared-secret access token — see `av auth`). Protected has a second choice: generate a new token or enter an existing one. An **Enterprise** mode exists as a seam for the commercial variant but is only reachable via `--mode enterprise`.

```bash
av init                                   # interactive: asks Anonymous/Protected, then opens the session
av init --mode local --yes --no-repl      # non-interactive: for scripts/CI, defaults to Anonymous
av init --mode local --protected          # non-interactive Protected + generate a new token
av init --mode local --token <token>      # non-interactive Protected + join an existing registry
av                                        # bare, in an initialized repo: reconnect + open the session
```

#### `av auth`

Manage the optional access-token gate ("Protected" mode). Unset means every route is open ("Anonymous"). Setting any token switches to "Protected" — every route, reads included, requires a valid Bearer token (except `GET /api/health`).

Two credential sources coexist: the owner's shared secret (`AV_API_TOKEN`) and optional **per-user tokens** (`AV_AUTH_USERS`, a `{username: token}` map). A request authenticates against either; per-user teammates who push with the default `anonymous` author get their username stamped as the commit author automatically.

```bash
av auth set-token              # generate a random token, write it, restart the server
av auth set-token <token>      # set a specific token (e.g. one a teammate already uses)
av auth clear                  # back to Anonymous
av auth status                 # report whether a token is configured (masked)
av auth add-user <name>        # grant NAME its own token (generated + printed once)
av auth add-user <name> <tok>  # ...or with a specific token
av auth list-users             # masked list of per-user tokens
av auth remove-user <name>     # revoke NAME's personal token
av auth rotate                 # mint a fresh owner token, invalidating the old one immediately
av auth rotate --user <name>   # rotate one user's personal token instead
av auth doctor                 # diagnose Protected-mode onboarding: token configured? server reachable? token actually authenticates?
```

Per-user flow: run `av auth add-user alice`, share Alice her token over a trusted channel; she puts it in her own repo via `av auth set-token <her-token>` and pushes as usual — her commits show up attributed to `alice` without any shared secret leaving your machine. Per-user tokens work everywhere the shared secret does, including the webui's token prompt.

If any CLI command hits a Protected registry with no/wrong token, it prompts interactively (saves it, then asks you to re-run) rather than failing with a generic error — or, non-interactively, prints exactly which command to run.

#### `av update`

Check PyPI for a newer release and optionally install it. `av init` also prints a one-line banner if you're behind, but never checks on routine commands — only here and at init time.

```bash
av update                       # check, then prompt to upgrade if one's available
av update --check               # report only, no prompt
av update --list-versions       # list every published version, newest first
av update --enable-auto-update  # opt in to silent auto-upgrade (off by default)
av update --disable-auto-update
```

With `--enable-auto-update` on, every `av` command checks once more for an update at exit and silently `pip install --upgrade`s if one's available. Off by default; explicit `av update` always works regardless.

```bash
av update --docker          # pull the latest published image; prompts before restarting
av update --docker --yes    # skip the restart confirmation
```

Only does real work from a real `pip install aether-vault` (against the GHCR-published `:latest` image); from a source checkout it tells you to `git pull` + `av webui --rebuild` instead.

#### `av help`

Every command supports `--help`, including the top-level `av` group itself.

```bash
av --help            # list every command
av commit --help     # options for a specific command
```

#### `av status`

Show staged, modified, deleted, and untracked files.

```bash
av status
```

#### `av config`

Set the LFS size threshold (in MB), the remote registry URL, and/or this repo's display name on a shared registry. Run with no arguments to print the current configuration (including the auto-generated `project_id`).

```bash
av config 100                              # 100 MB LFS threshold
av config --remote-url http://host:8000    # point this repo at a different registry
av config --name "my-llm-finetune"         # rename this repo's project (display only)
av config                                  # print current config
```

#### `av add`

Stage files or entire directories for the next commit. Supports `.safetensors` layer-splitting automatically.

```bash
av add src/train.py data/features.parquet weights/epoch_50.safetensors
av add .                                   # stage everything recursively
```

`av add .` skips anything matching a pattern in `.avignore` (gitignore-style, one glob per line) — see `av file --avignore` below to generate one.

#### `av file`

Generate scaffold files in the repo root.

```bash
av file --avignore       # writes a .avignore template
av file --avattributes   # writes a .avattributes template
```

Refuses to overwrite an existing file. `.avattributes` is gitattributes-style: glob patterns with staging directives, a later matching line's flags *replace* an earlier line's for the same path (they don't merge). Supported flags:

- `no-chunk` — store as a whole-file blob instead of content-defined chunks. Applies above the LFS threshold to the default chunkable set: `.pt .pth .ckpt .npz .h5 .hdf5 .pb .msgpack .bin .onnx .model .arrow .feather .pkl .pickle` (uncompressed/block-structured formats where a local edit only shifts nearby chunk boundaries).
- `chunk` — force-enable CDC for a glob outside that default set, e.g. a dataset export you've confirmed is edited append-only. `no-chunk` on the same matching line always wins over `chunk`. Deliberately *not* a default for compressed/columnar containers (`.parquet` with per-column compression, `.zip`/`.gz`/`.tar`/`.7z`) — a small logical edit there usually rewrites the whole compressed stream, so chunk boundaries don't survive and chunking adds overhead with no dedup payoff unless you've verified your export path is safe.
- `no-layer-split` — never split `.safetensors` into per-layer shards; store the whole file.

Worked example — a repo mixing model checkpoints, a safetensors head, and a parquet dataset the export pipeline only appends to:

```
models/frozen/** no-chunk no-layer-split
experiments/*.safetensors no-layer-split
datasets/exports/*.parquet chunk
```

#### `av unstage`

Undo `av add` — without touching the working-tree files. Reverts each staged entry back to its last-committed state.

```bash
av unstage              # unstage everything currently staged
av unstage file1 file2  # unstage just these paths
```

#### `av commit`

Record a snapshot of the staged files into the local DAG. Attach arbitrary ML metrics and labels directly to the commit.

```bash
av commit -m "LSTM tuned on Q2 data" \
  --tag production \
  --metric sharpe=2.45 \
  --metric drawdown=0.12 \
  --metric val_loss=0.034
```

`av add` only re-stages a file when its content hash actually changed, so running `av add .` again right after a commit with no new changes correctly reports `Nothing to commit`. If the remote registry is unreachable at commit time, the commit is still saved locally and queued in `.av/pending_push` — it syncs when the server comes back up (see `av push`).

#### `av push`

Retry syncing locally committed commits that couldn't reach the remote registry. Every `av commit` also auto-retries the queue when the server is back up.

```bash
av push
```

#### `av clone`

Materialize a fresh working copy of a project someone else already pushed — the team-collaboration entry point. Resolves the project by exact id, exact name, or unique name prefix from the registry's project list.

```bash
av clone my-llm-finetune                 # into ./my-llm-finetune
av clone my-llm-finetune work-copy       # explicit target directory (must be empty/new)
av clone <project-id> --token <token>    # by id, joining a Protected registry
```

Full commit history comes down as cheap metadata; only the default branch's tip materializes its objects — older versions lazy-download on first checkout, so `av log`, `av handoff`, and `av checkout <old>` all work offline right after cloning.

#### `av pull`

Fetch the current branch from the registry and fast-forward onto it.

```bash
av pull            # fast-forward only
av pull --force    # discard uncommitted local changes instead of aborting
```

Deliberately **fast-forward-only**: when local and remote histories have diverged it refuses instead of guessing a merge — but the fetched commits are stored locally first, so it prints the exact command to resolve: `av merge <remote-tip>`.

#### `av log`

Show local commit history, newest first — no registry round trip, works fully offline.

```bash
av log                       # walk the parent chain from HEAD (default limit 30)
av log --limit 100           # more history
av log --branch feature-x    # start from another branch's tip
av log --all                 # every local commit across branches, timestamp-ordered
```

Branch tips are annotated git-style (`[a54a0b2] (HEAD, main) message`), with an indented detail line for author/timestamp when present plus tags and metrics.

#### `av branch` / `av checkout`

Create and switch between experiment branches. Missing model weights are automatically downloaded from the remote.

```bash
av branch feature-transformers
av checkout feature-transformers
av checkout main
```

Commits can be checked out by their full hash or any unique prefix of it — including the 7-character short form `av commit` itself prints (`av checkout a54a0b2`). An ambiguous prefix is rejected with an error asking for more characters. `checkout` refuses to run if you have uncommitted changes it would overwrite, unless you pass `--force` — `av stash` is the non-destructive alternative.

Every refusal exits non-zero (15) in both text and JSON mode.

#### `av tag`, `av show`, `av revert`, `av reset`, `av reflog`

Name a commit, inspect it, undo it, move a branch, and find the way back. Every command that takes a revision accepts a branch, a tag, `HEAD~N`, `REV^` or a short hash; an ambiguous prefix exits 15 and lists the candidates.

```bash
av tag v1 HEAD~1 -m "first release"      # annotated (signed when a key exists); moving a tag needs --force
av tag --list 'v*'                       # also: av tag show v1, av tag --delete v1
av show v1 --stat                        # header, metrics, signature status, what changed
av revert HEAD                           # a NEW commit that inverts one commit (--no-commit, --mainline N)
av reset --hard --yes HEAD~2             # --soft | --mixed (default) | --hard; the old tip stays in the reflog
av reflog -n 10                          # every move of HEAD, newest first
av policy set 'tag:release/*' --protect-tag   # forbid moving matching tags (exit 16)
```

Tags push with `av push`, arrive with `av pull`/`av fetch`/`av clone`, and queue in `.av/pending_tags` while the registry is unreachable.

#### `av remote`, `av ls-files`, `av ls-tree`, `av completion`, `av help`

```bash
av remote add backup http://backup:8000   # also: list, show, rename, set-url, remove (origin is the repo's own registry)
av push --remote backup                   # push, pull, fetch and clone all take --remote NAME
av ls-files --modified                    # --staged | --deleted | --others | --ignored
av ls-tree HEAD models -r                 # the files a commit records, optionally under a path
av completion bash                        # also zsh, fish, powershell
av help tag                               # --help of any (sub)command, with suggestions
```

#### `av rm`

Stop tracking paths; the next commit records the deletion. A file already gone from disk is accepted, so a pruned path can leave the tree.

```bash
av rm old_weights.bin            # untrack and delete
av rm --cached data/raw.csv      # untrack, keep the file on disk
av rm models/                    # every tracked path below a directory
```

#### `av restore`

Recover selected files or directories from a commit without moving HEAD or touching anything else, even in a dirty tree. Nothing is written unless every path is in the commit.

```bash
av restore --source a54a0b2 ml/versions/v12
```

#### `av merge`

Merge another branch or commit into the current branch — tree-level three-way merge against the nearest common ancestor. Per file, whichever side changed wins; if BOTH sides changed the same file differently the merge aborts cleanly (nothing touched) and lists the conflicts.

```bash
av merge feature-transformers           # fast-forward when possible, else two-parent merge commit
av merge feature-transformers -m "msg"  # custom merge commit message
av merge <commit-hash> --ours           # auto-resolve conflicts keeping this branch's versions
av merge <commit-hash> --theirs         # ... or taking the target's versions
av merge <target> --no-ff               # force a merge commit even when a fast-forward would do
```

Successful merges create a real two-parent commit that syncs to the registry and shows up in `av log`. Content-level line merging is intentionally out of scope — versioned payloads are binary artifacts; an honest abort beats a corrupt merge. `--force` bypasses an armed branch policy for this one merge (see `av policy` below).

#### `av fetch`

Downloads the objects one or more tracked paths need at HEAD into `.av/objects`, without touching the working tree. `checkout`/`stash pop`/`merge` already prefetch what they need automatically — `fetch` is for warming the local object store ahead of time (before going offline, or before a large `checkout`), or for pulling down just one named layer of a large layer-split checkpoint, a capability no competitor in the benchmark suite has at all.

```bash
av fetch checkpoint.pt                       # download everything model.pt needs at HEAD
av fetch --layer classifier_head model.safetensors   # just one named layer
av fetch --all                               # prefetch every object HEAD's tree references
```

`av --output json fetch <path>` reports exactly what moved: `{"fetched": [{"path","hash","bytes"}], "already_local": n, "bytes": n}`. Available via the SDK too: `r.fetch(["model.pt"], layers=["classifier_head"])`.

#### `av diff`

Semantic change summary between two refs/commits (default: HEAD vs its parent) — built on the layer/chunk hashes the core already produces, so it answers *what moved and by how much*, not just which files.

```bash
av diff                       # HEAD vs parent: layers moved, chunks reused, datasets touched
av diff feature-x             # HEAD vs another branch/commit
av diff v2 --from v1          # explicit base→target pair
av --output json diff v2      # machine-readable full breakdown (models[].moved, chunks, totals)
```

#### `av run`

First-class experiment runs: group every commit of a training effort, link lineage (parent runs), and keep the latest value per metric queryable server-side.

```bash
av run start fine-tune-v2        # commits now auto-tag run:<id> until finish
av run start --parent <run-id>   # lineage: 'descended from that run'
av run finish --metric final=0.31
av run finish --fail
av run list [--status completed]
av run show <run-id>             # linked commits + metrics summary + code pointer
```

`AV_RUN_ID=<id>` makes ANY process' commits join the run — zero integration required. The webui has a matching **Runs** tab with a live activity badge fed by the event stream.

#### `av context`

Agent context memory. Notes are append-only and durable; `export` renders the full `.avh` v2 document — lineage, semantic summary, replay recipe, metric trend, and the notes — so the next agent inherits intent without any API calls.

```bash
av context note "baseline established; next agent should tune LR"
av context note "dataset v3 fixed the NaN rows" --agent alice
av context show
av context validate              # structural check against the .avh v2 contract (jsonschema when installed, structural fallback otherwise)
av context search "LR schedule"                  # substring search over every note left so far
av context search "LR" --run <run-id> --since 2026-08-01  # scope to one run and/or a time window
av context export --format md --out CONTEXT.md   # also: avh | json
```

#### `av policy` / `av promote`

Promotion guardrails for autonomous loops: arm a per-branch metric policy, evaluated client-side before merges land (server-side authz is enterprise-tier).

```bash
av policy set main val_loss "<" --baseline-ref "main~1"
av policy set release val_loss "<" --threshold 0.35
av policy set main --require-signature                          # signature-only gate, no metric
av policy set release val_loss "<" --threshold 0.35 --require-signature   # both gates
av policy list / av policy remove main
av promote <candidate> --into main      # evaluate → checkout main → merge (two-parent)
av promote <candidate> --into main --dry-run   # preview the decision + deciding rule, touch nothing — exits 0 either way
av promote <candidate> --force          # conscious bypass, recorded in the merge message
av merge <target> --force               # same bypass at merge level (exit code 16 on deny)
```

`--require-signature` denies promotion/merge of a candidate with no valid embedded signature (exit 16) — tamper evidence, not a PKI; it does not bind a key to an identity. See `av registry keygen` under [`av registry`](#av-registry).

#### `av env`

Recipe-exact environment snapshots and reproduction recipes. Snapshots are content-addressed (the canonical snapshot's hash IS its id) and upload through the normal object flow at push, so any clone can reproduce an experiment's environment. The id (`snapshot_version: 2`) hashes only reproducibility-relevant identity (python, pins, seeds, CUDA toolkit version, a critical-env-var set) — machine-specific context (GPU model, driver, hostname, conda env, interpreter path) is captured but excluded, so equivalent environments on different machines/OSes share an id.

```bash
av env snapshot              # python + curated package pins → .av/env_snapshot.json + CAS
av env snapshot --full       # include complete pip freeze
av env replay                # print the reproduction recipe for the latest local snapshot
av env replay --dockerfile   # emit a multi-stage, non-root Dockerfile draft
av env replay --dockerfile --cuda 12.1.0   # nvidia/cuda base instead of python:slim
av env replay --out FILE     # write the recipe/Dockerfile to a file instead of stdout
av env replay <target>       # TARGET = run id, commit hash, or snapshot id
av env replay --validate     # resolve every pin against PyPI WITHOUT installing
av env replay --execute      # installs into a clean .av/replay-venv/<snapshot>/ by default
                             # never the interpreter running `av` itself
av env replay --execute --target-venv PATH   # create (if absent) + install into this venv instead
av env replay --execute --conda-env NAME     # install via `conda run -n NAME` instead
av env replay --execute --into-current       # explicit opt-out: install into the running
                                             # interpreter (sys.executable -m pip)
```

`av replay` works as a top-level alias; on another machine resolve by run id or the id in `.avh.replay`. Which env vars ride the hashed identity is configurable via `AV_ENV_CAPTURE_VARS` (comma-separated; default `CUDA_VISIBLE_DEVICES,PYTORCH_CUDA_ALLOC_CONF,OMP_NUM_THREADS,TOKENIZERS_PARALLELISM,HF_HOME,TORCH_HOME`).

#### `av watch`

Filesystem watcher for continuous training loops without framework plugins: stages + commits new/changed artifacts matching a pattern as soon as they stabilize (upload deferred; offline queue applies). Pure stdlib polling by default — no hard dependency; switches to real filesystem events when the optional `watchdog` extra is installed (`pip install aether-vault[watch]`), falling back to polling automatically otherwise.

```bash
av watch --glob "runs/*.ckpt" --interval 10 --debounce 5
av watch --max-commits 20    # exit after N auto-commits (CI-friendly)
```

**Failure modes:**
- **Editor atomic-save renames** (write-to-temp-then-rename, common in many training frameworks' checkpoint writers): the debounce window exists specifically for this — a file's `(mtime, size)` must be stable for `--debounce` seconds before it's staged, so a rename-in-progress doesn't get committed half-written.
- **Network drives / high-latency filesystems**: `--debounce` may need to be higher than the default 5s if stat() itself has meaningful latency, to avoid false "stable" reads mid-write.
- **Permission errors**: an unreadable path is skipped silently on that tick (matches Lightning's own "checkpoint not written yet" tolerance in `av_plugins`) — it's picked up on the next tick once readable, not reported as a hard failure.
- **The `--debounce` window is per-file wall-clock, not event-driven**, even under `watchdog` — a burst of writes to the same file keeps re-arming the timer; only a stretch of true stability commits it.
- **`watchdog` extra not installed**: falls back to the original interval-based `os.walk()` polling — same debounce/commit semantics, just discovers changes on a fixed cadence instead of immediately. Text-mode output states which mode is active.

#### `av registry`

Registry-level backup and attestation.

```bash
av registry export ./backup            # commits+refs+runs+objects archive, hashes re-verified
av registry attest <commit-hash>               # HMAC attestation tag via metadata commit (legacy, integrity-v0)
av verify  <commit-hash>               # verify the ed25519 commit signature (or a legacy attestation
                                       # tag); tampering after signing exits non-zero. Unsigned commits
                                       # are valid — tamper evidence, not a trust network
av verify  <hash> --signature FILE     # verify a DETACHED signature record instead — no
                                       # local config/registry access needed by the verifier
av registry keygen                     # generate an ed25519 signing keypair (.av/keys/, private 0600;
                                       # requires the [sign] extra) — commits are then AUTO-SIGNED
av registry keys list                  # every signing key this repo knows (active + archived)
av registry keys fingerprint           # this repo's active-key fingerprint, scriptable
av registry keys rotate                # archive the current key, generate a fresh one — old
                                       # commits keep verifying against their embedded old key
av registry export-signature <hash>    # standalone signature record for external audit
```

#### `av webhooks`

Signed event-webhook subscriptions on the registry — a subscriber gets an HMAC-SHA256-signed POST for every matching event, with per-webhook delivery health, exponential backoff, and dead-letter replay.

```bash
av webhooks add <url> --secret <secret>            # subscribe (--project to scope, --kind repeatable)
av webhooks list                                   # every webhook, secrets masked, health inline
av webhooks show <webhook-id>                      # config + health summary + last 5 delivery outcomes
av webhooks test <webhook-id>                      # deliver a signed ping now
av webhooks remove <webhook-id>                    # unsubscribe

av webhooks deliveries                             # this registry's delivery ledger, newest first
av webhooks deliveries --status dead               # only dead-lettered attempts
av webhooks deliveries --webhook-id <id> --kind commit --since 2026-08-01
av webhooks replay <delivery-id>                   # re-drive a failed/dead delivery (409 if already in flight)
av webhooks enable <webhook-id>                    # re-enable after auto-disable; clears the failure streak
```

A webhook auto-disables after `AV_WEBHOOK_DISABLE_AFTER` consecutive failures (0 = off, the default); retries back off exponentially up to `AV_WEBHOOK_RETRY_MAX_SECS` before a delivery dead-letters.

#### `av audit`

Read-side query surface for the registry's audit trail (every mutating API call is recorded with identity, action, project and the HTTP outcome).

```bash
av audit list                          # newest entries
av audit list --action commit.push     # exact action filter
av audit list --project <project-id>   # scope to one project
av audit list --since 2026-08-01 --limit 100
av audit list --username alice --outcome error     # actor + 4xx/5xx-only filter
av audit list --action-prefix commit.  --cursor <next_cursor>   # route-family filter, stable pagination

av audit export --format jsonl --out audit.jsonl   # filtered export for compliance (jsonl or csv)
av audit prune --before-days 90                    # admin-only, irreversible; prompts unless --yes
av audit prune --before-days 90 --dry-run          # report what WOULD be deleted, delete nothing, no prompt

av audit verify                                    # verify the hash chain is intact; reports the first broken row, if any
av audit verify --since-id <id>                    # only re-verify what's new since a previous check
av audit verify --export audit.jsonl               # verify OFFLINE from a local export — no server trust required for the chain itself
av audit verify --export audit.jsonl --expect-last-hash <hash>   # also fail (exit 15) if the export ends anywhere but at the head you recorded
```

Every row is hash-chained (`chain_hash`, migration `0016`) so tampering or deleting a row breaks verification from that point forward — see `development/architecture.md`'s Audit Log Hash-Chain Contract. Optional ed25519 signing (`AV_AUDIT_SIGNING_KEY_PATH`, server-side) adds non-repudiation for an export handed to a party with no database access.

#### `av stash`

Git-stash-style temporary shelving of uncommitted changes (staged + modified tracked files — not untracked or deleted files), so you can switch branches or pull without committing half-finished work.

```bash
av stash                    # shelve everything dirty (same as `av stash push`)
av stash -m "wip on lr"     # ...with a label
av stash list               # newest first
av stash pop [id]           # apply + delete (defaults to the most recent)
av stash apply [id]         # apply without deleting
av stash drop [id]          # delete without applying
```

v1 doesn't attempt conflict detection against a dirty tree on `pop`/`apply` — it overwrites whatever's currently at each path, same as a `checkout` would.

#### `av webui`

Launch the browser-based Web UI dashboard. Checks that Docker is running, starts the engine container, and opens `http://localhost:3000` automatically.

```bash
av webui                   # opens http://localhost:3000; skips rebuild if already healthy
av webui --rebuild         # force a fresh image after editing webui/ source
```

**Dashboard panels:** Dashboard overview (stats bar, SVG commit DAG, branch/metrics/commit teasers) · Commits (paginated, searchable, click-to-expand with file tree and added/removed/changed diff) · Branches (full list, untruncated tip details, commits-ahead count, expand, branch-from-here) · Metrics (full-size chart with toggles, metrics table, single-branch comparison) · Storage (CAS object/size stats, file-type breakdown, dedup ratio) · Weight Diff (drag two checkpoints for per-layer heatmap + drift chart) · Projects (every project that has pushed, with scoped-open button).

#### `av list-meta`

Display all registered tag labels and metric keys across the repository history.

```bash
av list-meta
```

#### `av graph`

Parse the repository's Python AST and generate an Obsidian-compatible Markdown vault of the full function call graph and dependency map.

```bash
av graph            # generate and attempt to launch Obsidian
av graph --update   # silently regenerate after code changes
```

#### `av handoff`

Agent context export. Generates a structured, machine-readable context snapshot for **AI agents** picking up the work — branch, commit, tags, metrics, model/dataset lineage, and optional freeform instruction note, in `.avh` (Aether Vault Handoff) JSON format. Every invocation also writes a human-readable Markdown note into `Aether-Handoff/`, indexed chronologically by a central hub file.

```bash
av handoff                              # write handoff.avh + a new Aether-Handoff/ snapshot
av handoff --update                     # refresh handoff.avh with the latest repo state
av handoff --note "fine-tune lr=0.001"  # attach freeform instructions for the next agent
av handoff --instructions-file task.md  # read instructions from a file instead
av handoff --diff-weights               # add a per-layer weight-diff vs. the parent commit
av handoff --since <commit-or-tag>      # diff against an arbitrary earlier commit/tag
av handoff init                         # create the Aether-Handoff/ folder structure only
av handoff log                          # list all snapshots taken so far
av handoff show <snapshot-id>           # print a previous snapshot's Markdown note
```

```
Aether-Handoff/
├── Handoff-Hub.md                # chronological index of every snapshot
├── snapshots/
│   ├── 2026-06-23T120000Z_abc123d.avh
│   └── 2026-06-23T120000Z_abc123d.md
└── latest.avh                    # always-overwritten copy of the most recent snapshot
```

`--diff-weights` reuses the per-layer safetensors hashes already produced during `av add` to report exactly which model layers changed since the parent commit.

#### `av gc`

Trigger a mark-and-sweep garbage collection on the remote server to purge orphaned storage shards and rebuild the Redis Bloom Filter. It marks from every commit the registry holds, so a commit you stepped away from with `av reset` (the old tip in `av reflog`) keeps its objects; the local `.av/` store is never pruned by `av gc`.

```bash
av gc
```

#### `av doctor`

Diagnose common repo and environment problems: native core availability, remote server reachability, index/pointer consistency, the pending-push queue, and leftover temp files from interrupted writes. Read-only by default — reports issues but does not modify anything.

```bash
av doctor                    # diagnose only
av doctor --fix              # repair what's safely recoverable
av doctor --fix --dry-run    # preview what --fix would do, without changing anything
av doctor --speed            # also print a read-only timing snapshot of this repo's hot paths
av doctor --resources        # also report memory: this process/daemon RSS, free RAM, effective staging workers, low-memory recommendations
av doctor --compose docker-compose.yml            # preview migrating a legacy two-container compose file to the consolidated engine image
av doctor --compose docker-compose.yml --write    # apply that rewrite in place — see docs/getting-started/migrate-engine-image.md
```

`--fix` re-links orphaned/stale `.av-pointer` files back to their objects (downloading from the remote if needed), clears `*.tmp.*` leftovers, and clears pending-push entries whose commit no longer exists locally while retrying the rest. Anything it can't safely recover is left as `[WARN]` rather than fabricated or silently dropped. `--speed` times `Index.load()`, `load_config()`, a working-tree scan, and local object-store stats — a quick way to spot where a specific user's repo is actually slow, as opposed to `av test --speed`'s synthetic, cross-machine-comparable numbers. `--resources` (V1.6.3) adds a `Resources` section (JSON: a `resources` object) with this process' and the daemon's RSS/peak, total/free RAM, the staging worker count and per-worker budget the automatic RAM cap resolved to, and a `recommended_profile` of `lowmem` or `default` with concrete knobs to set — see [Low-memory mode](#low-memory-mode).

#### `av test`

**Development only.** Runs Aether-Vault's own pytest suite from source. Requires an editable/dev install (`pip install -e .[dev]`) — not a tool for inspecting an end user's `.av/` repository (use `av doctor` for that).

```bash
av test                  # run the full suite
av test -k checkout      # only run tests matching "checkout"
av test --cov            # with a coverage report
av test --webui          # also run the webui/ Vitest suite (npm test) after the Python suite
av test --speed          # also run a synthetic speed benchmark of av's hot paths
av test --speed --webui  # ...and the webui/ Vitest bench suite (npm run bench) too
av test --lowmem         # one pytest subprocess per test file with a free-RAM floor (--min-free-mb, default 350)
av test --formal         # only the formal-verification tests (also --meta, --properties)
av test --impacted       # only tests that mention a module changed since HEAD (also --new: new/modified test files)
av test --where merge    # which test files cover a module; runs nothing
av test --repeat 5 tests/test_x.py   # run a selection N times, stop at the first failure (flake finder)
av test --slowest --junitxml out.xml # slowest 25 tests / a JUnit report
av test --light-hypothesis           # property tests with 25 examples instead of the profile default
```

`--lowmem` (V1.6.3) runs the same suite through `python/av_cli/lowmem_tests.py` — one fresh interpreter per test file (the known-heavy files in 40–60-test chunks), waiting for `--min-free-mb` of free RAM before each, resumable from a state file after a kill — and still refreshes the badge below from the merged counts. It is the way to get a full green run on a machine where one `pytest tests/` process gets OOM-killed; `scripts/run_tests_lowmem.py` is the same runner as a standalone script with `--files`, `--chunk-size`, `--reset` and pytest passthrough after `--`. Not combinable with `--webui`/`--speed` (run those separately).

`--speed` runs the same hot paths as `av doctor --speed` against disposable, fixed-size synthetic fixtures (so results are repeatable across machines and runs), plus `pytest --durations=20` to surface the slowest tests. Each probe prints next to a soft advisory budget — exceeding it only flags the row `SLOW`, it never fails the command. Combined with `--webui`, it also runs a small Vitest `bench()` suite covering the dashboard's graph-building and metrics-extraction logic.

A plain `av test` (no `-k`, no selection flag) also keeps this README's prose test counts and `tests/README.md`'s opening line in sync with the real result and refreshes `scripts/docs_facts.py`'s computed facts. The badge itself is a CI-fed Shields endpoint and is never rewritten here; selection flags (`--formal`, `--impacted`, `--repeat`, ...) never touch any of it.

The Playwright E2E suite (Weight Diff + dashboard, against a real `docker compose` stack) is separate, since it needs the live backend running:

```bash
docker compose up -d db redis aether-vault-server   # real backend the E2E flows talk to
python webui/e2e/seed_data.py                       # pushes 2 real commits via the actual av CLI
cd webui && npm run build && npm run start &        # or `npm run dev` for a quicker iteration loop
npx playwright test                                 # runs against http://localhost:3000
```

#### `av prove`

Builds the Lean 4 specs in `formal/` (see [`formal/README.md`](formal/README.md)). `--regen-cases` rewrites `tests/formal_cases/` from the models, `--check-sorry` scans for `sorry` without Lean, `--module M` builds one spec, `--list` lists them. Needs elan; point `AV_ELAN_HOME` at an isolated install so it never shadows another Lean on the machine.

#### `av benchmark`

**Development only.** Runs the cross-tool benchmark suite against **Git LFS**, **DVC**, and **MLflow** — see [`development/BENCHMARKS.md`](development/BENCHMARKS.md) for the latest captured numbers and [`benchmarks/README.md`](benchmarks/README.md) for the full flag reference. Requires `pip install -e .[dev,benchmarks]` to install DVC/MLflow as comparison targets (Git LFS is assumed already on `PATH`).

```bash
av benchmark                                          # run all 9 benchmarks, console output
av benchmark --only hashing_throughput                # scope to one benchmark (repeatable)
av benchmark --vs git-lfs --vs dvc                    # scope competitor columns (repeatable)
av benchmark --markdown development/BENCHMARKS.md     # regenerate the full Markdown report
av benchmark --baseline prior.json --save-json new.json   # regression-track av's own numbers
av benchmark --lowmem --min-free-mb 300               # one benchmark per fresh subprocess, free-RAM floor between them
```

Every result is a real measured number from a real subprocess/HTTP call — a tool that isn't on `PATH`, or whose primitive doesn't apply to a given benchmark, is shown as `not installed`/`N/A` with a footnote, never guessed at. Since V1.6.3 each `av` row also carries an `av peak RSS` column (peak resident memory of the timed `av` process tree; with the daemon warm that is the launcher client — the daemon's own RSS is in `av daemon status`), and `--lowmem` runs each benchmark in its own process so the whole suite fits a small machine; a benchmark that can't get `--min-free-mb` free within 60 s is reported as a `failed` row with a footnote, never dropped.

#### `av daemon`

**Opt-in, off by default.** A warm background process that serves `add`/`status`/`commit` —
the three commands run often enough for Python's own interpreter/import startup to matter —
without paying that cost on every invocation. It never changes what a command does: the
daemon runs the exact same code path as running the command directly, so it can only make
`av` faster, never behave differently; any connection problem falls back to the normal
in-process path silently.

```bash
av daemon start              # spawn a detached daemon for the current repo
av daemon status             # is one running, and for what pid/endpoint
av daemon stop                # stop it
av daemon restart
av daemon start --foreground  # run in this terminal instead — for debugging
```

Running `av daemon start` **is** the opt-in — `av` never auto-spawns one on its own unless
`AV_DAEMON=1` (or `.av/config`'s `"daemon": {"enabled": true}`) is set; `AV_NO_DAEMON=1`
always disables it outright regardless of anything else. Transport is a Unix domain socket
(POSIX) or a named pipe (Windows), never a network-visible port, secured by a per-daemon
random token exchanged over a mutual HMAC handshake; state lives under
`$XDG_RUNTIME_DIR/aether-vault/` (or `~/.aether-vault/run/` on Windows). A daemon started
from an older `av` install is simply unreachable to a newer client (the endpoint name itself
encodes the CLI version, protocol version, Python version, and install path) — no stale
daemon can ever silently serve a mismatched version.

#### RSI control plane

Versioning the improver (agent code/prompts/tools/policy), not just the model it
produces — see [`docs/agents/rsi-operator-guide.md`](docs/agents/rsi-operator-guide.md) for the full
continuous walkthrough and every flag; brief pointers below.

```bash
av improver register --code agent.py --prompt system.md   # version the agent's own stack
av improver propose --diff change.diff --rationale "why" --risk low   # structured self-edit
av improver apply <change-set-id>                          # mint the next version
av improver promote <improver-id>                           # dual-gate: separate from `av promote`
av improver rollback                                        # one command to last known-good
```

`av canary register/run/status` — small, fixed capability checks that must not regress
before an improver promotes. `av freeze on/off/status` and `av incident rollback` — the
global kill-switch and one-command recovery (freeze + restore last-good improver).
`av eval register/freeze/score/reveal` — a held-out, frozen, content-addressed eval
vault a training token cannot write to. `av budget set/consume` — compute/storage/step
quotas that stop a run on their own (`budget_exhausted`, exit 17). `av review approve/
reject` and `av critique add/resolve/waive` — a reviewer gate distinct from the model
promotion policy, with self-review rejected server-side. `av lineage link/show`,
`av search runs`, `av strategy add/search`, `av lessons update/show`, `av blackboard
post/resolve` — causal credit assignment and cross-lineage memory beyond `.avh`'s
per-repo notes. `av sandbox run/status/cancel/logs/queue` and `av replay-actions` —
pluggable isolated execution (`local`/`docker`/`kubernetes`/`slurm`, one protocol) plus
deterministic replay of agent decisions, not just training code. `av tools manifest
show/set/verify` — per-improver-version tool permission manifests a sandbox job is
checked against before it ever runs. `av policy pack publish/show/log/verify` — signed,
hash-chained policy-as-code; publishing a new pack is itself an audited, versioned event.

`examples/rsi_loop/` is a deterministic, no-API-key reference agent driving this whole
loop end to end through `av_sdk.Repo` — propose → sandbox-apply → canary → dual-gate
promotion (denied, then reviewed and allowed) → lessons → a budget that stops itself.

#### `av tenant` / `av user` / `av role` / `av token`

DB-backed identity and RBAC, administrable remotely (no shell access to the registry
host needed) — the enterprise-path counterpart to `av auth`'s `.env`-based tokens, which
keep working unchanged alongside these.

```bash
av tenant create <slug> <name>                       # provision a new tenant (admin-scoped)
av tenant show                                       # the tenant your current credential resolves to
av user create <username> --email <email>            # create a user in your tenant
av user list                                         # list users in your tenant
av user suspend <user-id>                            # suspend a user, revoking their tokens/sessions
av role list                                         # the 6 built-in roles + any custom ones
av role grant user <user-id> <role-id>               # bind a role to a subject (user/group/token)
av role bindings                                     # list active role bindings
av role revoke <binding-id>                          # remove a role binding
av token create <name>                               # mint a DB-backed API token (remote, revocable)
av token list                                        # list this tenant's tokens (hash never shown)
av token revoke <token-id>                           # revoke immediately
```

Hard multi-tenancy (`tenant_id` on every project-scoped table, an application-level
guard, and Postgres row-level security enforced via a dedicated non-superuser DB role) is
gated behind `AV_TENANCY_ENFORCE` (server-side env var, off by default) — see
`development/architecture.md`'s Tenancy Isolation section.

#### `av login` / `av idp` / `av scim`

SSO (OIDC + SAML 2.0) and SCIM 2.0 provisioning. An admin registers an IdP once
(`av idp add`); every user after that authenticates against it directly — no shared
secret token to distribute.

```bash
av idp add my-okta --kind oidc --issuer <url> --client-id <id> --client-secret <secret> \
    --jit --group-role 'Engineering=maintainer'    # register an IdP (admin-scoped)
av idp list                                        # providers configured for your tenant
av idp test my-okta                                # confirm the IdP's metadata is reachable
av login --provider my-okta                        # device-code flow: opens a browser, polls until approved
av whoami                                          # the identity/tenant/roles your session resolves to
av logout                                          # clear the local session

av scim status                                     # confirm /scim/v2 is mounted and reachable
av scim token create okta-connector                # mint the `scim`-scoped Bearer token for your IdP's connector
```

Sessions persist to `~/.aether-vault/session.json` (user-level, not per-repo) and are
picked up automatically by every other command via `resolve_remote()` — no separate
"login mode" flag needed once you've run `av login`. `av init --mode enterprise` drives
the same device-code flow during repo setup.

#### `av admin backup`

Operator-facing disaster recovery — not repo-scoped, run against infrastructure
directly. See [`docs/operations/dr.md`](docs/operations/dr.md) for the full picture, including the real
destroy-and-restore drill and why this command never auto-detects "the local docker
stack" the way `av auth` does.

```bash
av admin backup create OUTPUT_DIR --database-url URL --data-dir PATH
av admin backup verify BACKUP_DIR
av admin backup restore BACKUP_DIR --database-url URL --data-dir PATH --force
```

---

#### Research toolkit

General tools are top-level; domain tools sit under a head command with `--flags` for the extras
(`pip install aether-vault[sci|aero|physics|math|quant]`). Full examples in
[`docs/guide/research-toolkit.md`](docs/guide/research-toolkit.md).

```bash
av inspect weights.safetensors [--stats] [--units] [--match GLOB] [--max-arrays N]   # also REF:path
av diff v2 --from v1 --content [--rtol X] [--atol X] [--device cpu|cuda|auto] [--max-arrays N]
av units convert VALUE SRC DST
av units check [--file F | --commit REF] --expect key=unit
av sweep create --name N --spec FILE [--grid | --random K] [--seed S]
av sweep run SWEEP_ID [--parallel N] [--sandbox] [--dry-run] [--timeout S] [--rerun-failed]
av sweep list | show SWEEP_ID | best SWEEP_ID [--metric M] [--direction min|max]
av compare runs RUN_IDS... | commits REFS... [--metrics a,b] [--format table|md|csv] [--out F]
av card model|data REF [--out F] [--commit] [--inspect] [--max-inspect-mb N]
av repro capture [--run ID] [--cmd C] [--outputs GLOB]
av repro check RUN_ID [--cmd C] [--rtol X] [--atol X] [--metrics a,b] [--outputs GLOB] [--timeout S]
av physics validate --pred P --ref R [--fields a,b] [--norm ...] [--mask M] [--device D] [--record] [--strict]
av physics check ARRAYS_FILE --spec FILE [--record]
av physics uq --samples S --truth T [--fields a,b] [--level 0.9] [--record]
av aero isa ALTITUDE [--unit m|ft] [--geopotential] [--delta-t K]
av aero nondim --velocity V --length L (--altitude H | --rho R --mu M --temperature T) [--mean-free-path M]
av aero sim CASE [--solver auto|openfoam|su2|cgns|fmu] [--converged-below X] [--commit] [--tag T]
av math lean [DIRECTORY] [--build | --no-build] [--diff REF] [--timeout S] [--adapter]
av math sympy EXPR_A EXPR_B [--symbols x,y] [--assume ...] [--numeric-samples N] [--file F] [--adapter]
av quant metrics FILE --returns-col C [--freq F] [--rf R] [--ic LABEL --signal-col S] [--record]
av quant leakage --features F --labels L --time-col T [--feature-time-col C] [--label-time-col C]
av quant cv --times FILE --time-col T [--n-splits K] [--purge N] [--embargo X] [--walk-forward --train N --test M] [--commit]
av quant dsr (--sweep ID | --sharpes FILE) [--obs N] [--trials N] [--pbo --returns-matrix FILE] [--record]
av quant backtest DIRECTORY [--equity F] [--trades F] [--config F] [--data-ref REF] [--run NAME]
```

`--record`/`--commit` write `physics.*`, `quant.*` and `sim.*` metrics through the normal commit
path, so `av policy set`/`av promote` can gate on them.

#### Machine migration and hardware

```bash
av migrate export --dest D:\ [--include-secrets] [--no-claude] [--only PATH] [--allow-dirty] [--registry-backup] [--dry-run]
av migrate import --source D:\av-transfer [--repo DIR] [--home DIR] [--yes] [--dry-run]
av migrate verify --manifest D:\av-transfer\manifest.json [--repo DIR] [--home DIR]
av hardware show
av hardware verify [--quick] [--cpu-only] [--save]
av hardware profile [--set workstation|default|lowmem]
av test --workers auto                    # pytest-xdist; not with --lowmem
```

See [`docs/getting-started/new-machine.md`](docs/getting-started/new-machine.md). Secrets (`.env`, `*.key`, `.av/keys/`) are skipped
unless `--include-secrets`.

---

## Release Process

A release is exactly one manual step, deliberately no automatic release on
every push to `main`, only on an explicitly pushed version tag
(`.github/workflows/release.yml`, triggered on `push: tags: ["v*.*.*"]`):


```powershell
git tag v0.1.0
git push origin v0.1.0
```


This then automatically runs (no manual version bump anywhere in the repo,
`pyproject.toml` reads the version straight from the tag via
`setuptools-scm`):


1. The test suite (`pytest`), a failure blocks the release entirely.
2. PyPI publishing via Trusted Publishing (OIDC), no PyPI token is stored as a GitHub secret.
3. Docker image build and push to `ghcr.io/leon1706-lol/aether-vault-engine`, tagged with the version number and `:latest`, and mirrored to `12leon/aether-vault-engine` on Docker Hub when the `DOCKERHUB_USERNAME`/`DOCKERHUB_TOKEN` secrets are set.


**One-time manual setup, before the first tag is ever pushed** (can't be
done from here):


- Create a "Trusted Publisher" on pypi.org for this project (pointing at `leon1706-lol/Aether-Vault` + the `release.yml` workflow file).
- After the very first tag push: check the **Packages** tab of this repo to see whether the new `aether-vault-engine` package is private, and switch it to public if needed so `docker pull` works for everyone.

---

## Roadmap

No open items — shipped milestones (clone/pull, log, merge, chunk dedup, Alembic migrations, CORS + rate-limit hardening, cp310–cp314 wheels, per-user auth, merge visualization, and the V1.6.3 footprint phase: bounded memory everywhere, `av doctor --resources`, low-memory runners — see [`development/MEMORY.md`](development/MEMORY.md)) live in the [CHANGELOG](development/CHANGELOG.md) and GitHub Releases.

---

## Enterprise Roadmap (Commercial Variant)

**Disclaimer:** the enterprise surface shipped to date (SSO, SCIM, RBAC, hard multi-tenancy, audit chain, HA, DR, metrics — full detail in the [CHANGELOG](development/CHANGELOG.md)) is a functional demo of the architecture, not a sold or operated commercial product. What's left to become one:

| Feature | Description |
|---|---|
| **Infrastructure-as-code (OpenTofu/Terraform)** | A provider/module to declaratively stand up and manage a tenant's stack. Today, deployment is manual (`docker compose`, `helm template`) |
| **Kubernetes** | The Helm chart (`deploy/helm/aether-vault/`) is schema-verified only (`helm template \| kubeconform`), never drilled on a real cluster — no operator, no automated upgrade/rollback, no live multi-tenant cluster story |
| **Cloud** | A managed/hosted offering (marketplace listing or first-party SaaS) — today the product is self-hosted only |
| **Billing** | Usage metering, plan enforcement, invoicing — none exists; every feature is a flag an operator sets themselves, with no metered cost attached |

---

<p align="center">
  Built by <strong>Leon Schwarzkopf</strong>, <a href="mailto:leonschwarzkopf08@gmail.com">leonschwarzkopf08@gmail.com</a>
</p>

---

<div align="center">
  <sub>Aether Vault</sub>
</div>
