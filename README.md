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
| Test files | <!--fact:tests.files-->218<!--/fact--> (counts and coverage: the badges above, fed by CI) |
| Formal specs / theorems | <!--fact:formal.specs-->35<!--/fact--> / <!--fact:formal.theorems-->319<!--/fact--> (Lean 4, [`formal/`](formal/README.md)) |
| Fuzz targets | <!--fact:fuzz.targets-->17<!--/fact--> (Python) plus C++ libFuzzer harnesses |
| Benchmarks | <!--fact:benchmarks.count-->9<!--/fact--> against Git LFS, DVC and MLflow ([`BENCHMARKS.md`](development/BENCHMARKS.md)) |
| CLI commands / exit codes | <!--fact:cli.commands-->263<!--/fact--> / <!--fact:exit_codes.count-->13<!--/fact--> |
| Published JSON schemas | <!--fact:schemas.count-->16<!--/fact--> |
<!-- AV:STATUS_END -->

Computed from the repository by `scripts/docs_facts.py` (a test fails if a value goes stale).

## Install

```bash
pip install aether-vault                                      # CLI + registry server + plugins
docker pull ghcr.io/leon1706-lol/aether-vault-engine:latest   # engine image (registry + dashboard)
docker pull 12leon/aether-vault-engine:latest                 # same image on Docker Hub
```

| Requirement | Notes |
|---|---|
| Python 3.10+ | for the `av` CLI |
| Docker + Compose | only for Local mode's registry and Web UI; `av init` detects it |
| C++ build tools + CMake | only if pip builds from source (no prebuilt wheel for your platform) |

Development install:

```bash
git clone https://github.com/leon1706-lol/Aether-Vault
cd Aether-Vault
pip install -e .[dev]
```

## Quickstart

```bash
av init --mode local --yes --no-repl              # anonymous local repository
av add train.py model.safetensors                 # stage code and weights together
av commit -m "baseline" --metric val_loss=0.034   # one atomic commit; offline-safe
av push                                           # drain to the registry (queues if unreachable)
```

- `av init` without flags lets you pick Local or Enterprise and opens an interactive shell.
- Every command also works as a one-off outside the shell.
- Full walkthrough: [`docs/getting-started/first-repo.md`](docs/getting-started/first-repo.md). Everything else is on the [documentation site](https://leon1706-lol.github.io/Aether-Vault/).

## Known Limitations

- **Perf #4 (no-op status/add)** — ~1x faster than Git LFS at interpreter startup. Open finding, tracked in `development/BENCHMARKS.md`.
- **Not yet run against real infrastructure** — a real Kubernetes HA drill and a live external identity provider (SSO/SCIM) are on `todo.md`'s future-testing list.
- **License** — PolyForm Noncommercial, so the OpenSSF Best Practices "FLOSS license" criterion is deliberately unmet.

## Table of Contents

- [Install](#install)
- [Quickstart](#quickstart)
- [Known Limitations](#known-limitations)
- [Architecture](#architecture)
- [Modules and documentation](#modules-and-documentation)
- [Framework Plugins](#framework-plugins)
- [Benchmark Comparison](#benchmark-comparison)
- [Formal Verification](#formal-verification)
- [Test Suite](#test-suite)
- [Low-memory mode](#low-memory-mode)
- [For Agents](#for-agents)
- [CLI Reference](#cli-reference)
- [Release Process](#release-process)
- [Roadmap](#roadmap)

---

## Architecture

What happens on your machine (the registry, sync and release flow is diagrammed in [`docs/guide/remotes-and-sync.md`](docs/guide/remotes-and-sync.md)):

```mermaid
graph TD
    Plugins("av_plugins<br>(Lightning · Transformers · vanilla PyTorch callbacks)")
    CLI("av_cli<br>(version control · sync · run/env/policy · research toolkit ·<br>registry/audit/admin · RSI control plane · dev tools)")
    CPP("aether_core (C++)<br>(splits safetensors, CDC-chunks checkpoints,<br>hashes in parallel — AV_THREADS/--threads)")
    LocalDAG(".av/<br>(commits · branch refs · Merkle index · pointers)")
    PendingQ("pending_push queue<br>(.av/pending_push — offline-resilient commits)")
    WebUI("Web UI<br>(dashboard · commits · branches · metrics · storage · weight diff)")
    Vault("Obsidian Vault<br>(av graph · av handoff → Markdown notes)")
    Daemon("av daemon<br>(auto-spawned warm process, Unix socket / named pipe,<br>HMAC-token auth)")

    Plugins -- "drive in-process" --> CLI
    CLI -- "reads and hashes files" --> CPP
    CLI -- "stages, restores, repairs, stashes" --> LocalDAG
    CLI -- "queues commits when unreachable" --> PendingQ
    CLI -- "starts container, opens browser" --> WebUI
    CLI -- "graph / handoff snapshot" --> Vault
    CLI -- "launcher hands hot commands to a warm process;<br>falls back silently" --> Daemon
```

- One registry serves any number of repos; each repo has its own `project_id`, while the object store is deduplicated across all of them.
- Point a repo at another registry with `av config --remote-url`.
- Per-subsystem contracts (staging, commit, sync, merge, restore, GC, auth, transport, webui, plugins, release): [`development/architecture.md`](development/architecture.md).

## Modules and documentation

| Module | What it owns | Docs |
|---|---|---|
| `python/av_cli/` | The `av` CLI: commands, local DAG/CAS, sync, merge, chunking, signing, doctor | [README](python/av_cli/README.md) |
| `python/av_server/` | FastAPI CAS registry (PostgreSQL + RedisBloom) | [README](python/av_server/README.md) |
| `python/av_plugins/` | Lightning / Transformers / MLflow / PyTorch auto-commit callbacks | [README](python/av_plugins/README.md) |
| `src/` | C++17 core (`aether_core`): hashing, safetensors split, CDC chunker | [README](src/README.md) |
| `tests/` | 3,651-test suite across 218 files | [README](tests/README.md) |
| `webui/` | Next.js dashboard incl. Weight Diff, Playwright E2E | [README](webui/README.md) |
| `benchmarks/` | Nine cross-tool benchmarks vs Git LFS / DVC / MLflow | [README](benchmarks/README.md) |
| `scripts/`, `docker/` | Developer utilities; engine image assets | [scripts](scripts/README.md), [docker](docker/README.md) |
| `docs/` | Guides, contracts, runbooks, SLA/SLO, generated reference | [README](docs/README.md) |

| Project document | What it is |
|---|---|
| [`architecture.md`](development/architecture.md) | What the system **is**: one contract per subsystem |
| [`infrastructure.md`](development/infrastructure.md) | How to **run** it: compose stack, env vars, migrations, releases |
| [`threat-model.md`](development/threat-model.md) | Assets, actors, trust boundaries, mitigations |
| [`CHANGELOG.md`](development/CHANGELOG.md) · [`Probleme.md`](development/Probleme.md) | Build history · audit log of findings |
| [`MEMORY.md`](development/MEMORY.md) | Memory envelope, budgets and low-memory knobs |
| [`todo.md`](todo.md) | Owner's planning canvas; rewritten as priorities change |
| [`CONTRIBUTING.md`](CONTRIBUTING.md) · [`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md) | Dev setup, conventions, community standards |
| [`SECURITY.md`](SECURITY.md) · [`VERSIONING.md`](VERSIONING.md) · [`LICENSE`](LICENSE) | Reporting and trust chain · SemVer per surface · PolyForm Noncommercial 1.0.0 |

The MkDocs site at <https://leon1706-lol.github.io/Aether-Vault/> is built from [`docs/`](docs/README.md) on every green `master` run. Preview locally with `python scripts/build_docs.py && mkdocs serve`.

---

## Framework Plugins

Auto-commit checkpoints during training; each callback commits with the step/epoch as message, attaches numeric metrics and flushes a final `av push`.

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

# Vanilla PyTorch: an object your own loop calls explicitly
from av_plugins.pytorch import AetherVaultCheckpointer
with AetherVaultCheckpointer("checkpoints/", tag="experiment-1", dataset_paths="data/train.pt") as ckpt:
    for epoch in range(n_epochs):
        train_one_epoch(...)
        ckpt.save(model, epoch=epoch, optimizer=optimizer, metrics={"val_loss": val_loss})
```

- `dataset_paths` is staged once at training start and tagged `dataset` for lineage.
- Re-importing an unchanged checkpoint is a no-op; scoped commits leave your staged files untouched.
- Resume with `load_checkpoint(latest_checkpoint("checkpoints/"), model=model, optimizer=optimizer)` from `av_plugins.pytorch`.
- Import existing artifacts: `av import-lightning`, `av import-transformers`, `av import-mlflow <run_id>` (needs `[mlflow]`), `av import-pytorch`, each with `--tag`.
- [HOL Guard](https://github.com/hashgraph-online/hol-guard) ships a `command.aether-vault` extension that reviews risky `av` commands (`commit`, `push`, `gc`, `checkout --force`, `promote`, `stash drop`, `audit prune`) before an agent runs them; it needs no changes here ([pull request](https://github.com/hashgraph-online/hol-guard/pull/2935)).

---

## Benchmark Comparison

`av benchmark` runs 9 reproducible benchmarks against **Git LFS**, **DVC** and **MLflow**. Every number is a real subprocess or HTTP measurement; a tool that cannot run a benchmark shows `not installed` or N/A, never a guess.

<!-- AV:BENCH_TABLE_START -->
| # | Benchmark | vs. best competitor | Notes |
|---|---|---|---|
| 1 | Hashing Throughput at Scale | ~6–33x faster than Git LFS | 4 GOOD; measured against DVC, Git LFS |
| 2 | Safetensors Layer-Dedup Storage Savings | **63% smaller** than Git LFS | 1 GOOD; measured against DVC, Git LFS, MLflow |
| 3 | Commit + Push Latency, End-to-End | ~1.7–6.2x faster than the best competitor | 4 GOOD; measured against DVC, Git LFS, MLflow |
| 4 | No-Op status/add Speed at Scale | ~1.1–1.2x faster than Git LFS | 2 OK; measured against DVC, Git LFS |
| 5 | Cold Clone / First Pull Time | ~2.4x faster than DVC | 1 GOOD; measured against DVC, Git LFS |
| 6 | Partial-Checkpoint Fetch (Layer-Level Pull) | faster on 1 of 2 operations; slowest: fetch whole checkpoint (Python API) ~1.3x slower than MLflow; fetch single layer: unique capability (24 ms) | 1 GOOD · 1 OK; measured against DVC, Git LFS, MLflow |
| 7 | Storage Footprint Over N Versions | **63% smaller** than Git LFS | 5 GOOD · 1 OK; measured against DVC, Git LFS, MLflow |
| 8 | Concurrent Multi-User Push Throughput | Aether-only (38 ms / 8 concurrent pushes) | no competitor primitive |
| 9 | Garbage Collection Throughput | Aether-only (223 ms / gc after 20 objects) | no competitor primitive |
<!-- AV:BENCH_TABLE_END -->

- Method, raw numbers and the rating legend: [`development/BENCHMARKS.md`](development/BENCHMARKS.md) (native launcher + warm daemon) and `development/BENCHMARKS-cold.md` (`--no-daemon`).
- Where to download a fresh capture: [`benchmarks/README.md`](benchmarks/README.md#where-a-real-capture-actually-runs-v161).

---

## Formal Verification

- The pure decision logic is modeled in Lean 4 + Mathlib under [`formal/`](formal/README.md): <!--fact:formal.specs-->35<!--/fact--> specs, <!--fact:formal.theorems-->319<!--/fact--> theorems.
- A function inventory classifies every top-level function as modeled or explained; generated cases run against the real Python and C++.
- `av prove` builds the specs; `av test --formal` runs the differential, drift, no-`sorry` and inventory tests without Lean.
- What covers what: [`development/verification.md`](development/verification.md).

---

## Test Suite

The full suite (`av test` or `pytest tests/ -q`) runs 3,651 tests across 218 files: CLI, C++ bindings, live registry, plugins, webui logic and the RSI control plane. A plain `av test` keeps these counts in sync; the test and coverage badges are fed by CI.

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
av test -k checkout      # scope to one feature
av test --cov            # with coverage
av test --webui          # + webui/ Vitest suite
av test --lowmem         # one subprocess per test file (small machines)
```

---

## Low-memory mode

- Every memory-relevant path is bounded and has a knob; budgets and the derivation are in [`development/MEMORY.md`](development/MEMORY.md).
- `av doctor --resources` prints the live picture for your machine and recommends settings.
- Reference 3.9 GB box: staging peak 160 MB → 97 MB → 33 MB with the first two knobs; a 1 GiB safetensors `add` peaks at 63 MB regardless of size.

| CLI knob | Effect |
|---|---|
| `AV_STAGE_WORKERS_MAX=2` | hard cap on parallel staging workers |
| `AV_STAGE_BUFFER_MB=8` | stream safetensors layers above 8 MiB through a temp file (default 32) |
| `AV_STAGE_RESERVE_MB=512` | keep more free RAM out of the automatic worker cap (default 256) |
| `AV_NO_DAEMON=1` | no resident daemon; `AV_DAEMON_TRIM_SECS=5` trims it sooner instead |

- Registry stack knobs (`AV_ENGINE_ROLE=server`, `AV_ENGINE_MEM_LIMIT`, `AV_DB_MEM_LIMIT`, `AV_PG_SHARED_BUFFERS`, …) and the Windows `.wslconfig` advice: [`docs/getting-started/low-memory.md`](docs/getting-started/low-memory.md).
- Suite and benchmarks on a small machine: `av test --lowmem`, `av benchmark --lowmem --only hashing_throughput`, `python scripts/rss_scoreboard.py --out-json out.json --out-md out.md`.

---

## For Agents

Agents are first-class operators. Four stable contracts (start at [AGENTS.md](AGENTS.md)):

1. **JSON envelopes + exit codes** — `av --output json <cmd>` emits `{"ok": true, "data": {…}, "error": null, "meta": {"command": "…"}}`; failures set `ok:false` with an `error.code` and exit codes 10–22 ([table](docs/agents/for-agents.md)).
2. **Python SDK** — `from av_sdk import Repo`; same single-writer path as the CLI, typed `SDKError`.
3. **Event stream + webhooks** — `GET /api/events?since=<id>&kinds=commit&wait=25`; HMAC-signed deliveries managed via `av webhooks`.
4. **.avh v2 context memory** — lineage, semantic summary, replay recipe and append-only notes the next agent inherits.

- Narrative walkthrough: [`docs/getting-started/first-repo.md`](docs/getting-started/first-repo.md). Contracts: [`docs/agents/contracts.md`](docs/agents/contracts.md). Index: [`docs/README.md`](docs/README.md).
- Every command on those pages is tested against the live CLI (`tests/test_docs_commands.py`).

---

## CLI Reference

Generated from the live CLI: [`docs/reference/cli.md`](docs/reference/cli.md). Add `--output json` to any command for the stable envelope.

| Area | Commands | Guide |
|---|---|---|
| Repository | `init` `status` `config` `add` `file` `unstage` `rm` `restore` `stash` `ls-files` `ls-tree` | [concepts](docs/guide/concepts.md) |
| History | `commit` `log` `show` `diff` `branch` `checkout` `merge` `revert` `reset` `reflog` `tag` | [branching](docs/guide/branching-and-merging.md) |
| Sync | `push` `pull` `fetch` `clone` `remote` `gc` | [remotes and sync](docs/guide/remotes-and-sync.md) |
| Runs and lineage | `run` `env` `context` `handoff` `watch` `list-meta` `graph` | [runs](docs/guide/runs-and-lineage.md) |
| Policy and trust | `policy` `promote` `registry` `audit` `webhooks` `auth` `verify` | [policies](docs/guide/policies-and-promotion.md) |
| Research toolkit | `inspect` `units` `sweep` `compare` `card` `repro` `migrate` `hardware`, heads `aero` `physics` `math` `quant` | [research toolkit](docs/guide/research-toolkit.md) |
| RSI control plane | `improver` `canary` `freeze` `incident` `eval` `task` `plan` `budget` `scheduler` `review` `critique` `lineage` `search` `strategy` `lessons` `blackboard` `sandbox` `replay-actions` `tools` | [RSI guide](docs/agents/rsi-operator-guide.md) |
| Enterprise | `tenant` `user` `role` `token` `login` `logout` `whoami` `idp` `scim` `admin backup` | [operator guide](docs/operations/enterprise-operator-guide.md) |
| Plugins | `import-lightning` `import-transformers` `import-mlflow` `import-pytorch` | [plugins](docs/guide/plugins.md) |
| Tooling | `daemon` `doctor` `update` `webui` `completion` `help` | [daemon](docs/guide/daemon.md) |
| Development only | `test` `prove` `benchmark` | [testing](docs/testing/testing.md) |

- **Daemon**: auto-spawned per repo by default; serves hot commands from a warm process with identical output. `AV_NO_DAEMON=1` disables it.
- **`av test`**: `--formal`, `--meta`, `--properties`, `--impacted`, `--new`, `--where MODULE`, `--repeat N`, `--lowmem`, `--webui`, `--cov`.
- **`av benchmark`**: `--only NAME`, `--vs TOOL`, `--markdown PATH`, `--save-json PATH`, `--baseline PATH`, `--no-daemon`, `--lowmem`.

---

## Release Process

- A release is one manual step: push a version tag (`git tag v0.1.0 && git push origin v0.1.0`). `release.yml` runs on `v*.*.*` tags only.
- The version comes from the tag via `setuptools-scm`; there is no manual bump.
- Pipeline: tests (a failure blocks the release) → PyPI via Trusted Publishing (OIDC, no stored token) → engine image to GHCR and Docker Hub → SBOM and provenance attestations on the release.
- Details and one-time setup (PyPI Trusted Publisher, Packages visibility): [`VERSIONING.md`](VERSIONING.md#release-pipeline).

---

## Roadmap

- No open items; shipped milestones live in the [CHANGELOG](development/CHANGELOG.md) and GitHub Releases.
- **Enterprise surface** (SSO, SCIM, RBAC, multi-tenancy, audit chain, HA, DR, metrics) is a functional demo of the architecture, not a sold or operated product. Still missing: Terraform/OpenTofu module, a drilled Kubernetes story (the Helm chart is schema-verified only), a hosted offering, and billing.

---

<p align="center">
  Built by <strong>Leon Schwarzkopf</strong>, <a href="mailto:leonschwarzkopf08@gmail.com">leonschwarzkopf08@gmail.com</a>
</p>

---

<div align="center">
  <sub>Aether Vault</sub>
</div>
