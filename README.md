<p align="center"><img src="development/logo.png" width="220" alt="Aether-Vault logo"></p>

<h1 align="center">Aether-Vault</h1>

<p align="center">
  <strong>The version-control layer built for continuous & autonomous AI training.</strong>
</p>

<p align="center">Start with <a href="docs/lite/index.md"><strong>AV Lite</strong></a>: local, offline, no server. Grow into AV Main when you need it. <a href="#av-driver"><strong>AV Driver</strong></a> opens any version as a folder. <a href="#migrate-to-aether-vault"><strong>Migrate and integrate</strong></a> with the tools you already use.</p>

<p align="center">
  <img src="https://img.shields.io/badge/python-3.11%2B-FF8C00?style=flat-square&labelColor=1A1A1A&logo=python&logoColor=white" alt="Python 3.11+">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-PolyForm%20NC-0097E8?style=flat-square&labelColor=1A1A1A" alt="PolyForm Noncommercial"></a>
  <img src="https://img.shields.io/endpoint?url=https%3A%2F%2Fleon1706-lol.github.io%2FAether-Vault%2Fbadges%2Ftests.json&style=flat-square&labelColor=1A1A1A" alt="Tests">
  <img src="https://img.shields.io/pypi/v/aether-vault?style=flat-square&labelColor=1A1A1A&label=pypi&logo=pypi&logoColor=white&color=FF8C00" alt="PyPI">
  <img src="https://img.shields.io/pypi/v/aether-vault-lite?style=flat-square&labelColor=1A1A1A&label=pypi%20lite&logo=pypi&logoColor=white&color=FF8C00" alt="PyPI (AV Lite)">
  <img src="https://img.shields.io/pypi/v/aether-vault-driver?style=flat-square&labelColor=1A1A1A&label=pypi%20driver&logo=pypi&logoColor=white&color=FF8C00" alt="PyPI (AV Driver)">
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
  <a href="https://www.bestpractices.dev/projects/18102"><img src="https://img.shields.io/cii/level/18102?style=flat-square&labelColor=1A1A1A" alt="OpenSSF Best Practices"></a>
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

Aether-Vault is not git for big files. It is version control purpose-built for machine-learning work: **code + weights + datasets** in one atomic commit that checks out identically on any machine. It comes in two editions that share one engine and one repository format: **AV Lite** (`pip install aether-vault-lite`) is the local-first edition, with versioning, deduplication, layer splitting, history, restore, integrity checks and a remote client, and needs no server, account or background service; **AV Main** (`pip install aether-vault`) adds the registry server, research tools, runs, policies and enterprise administration. A repository made with AV Lite opens in AV Main without conversion. **AV Driver**, a core feature that installs with AV Main (`pip install "aether-vault-lite[driver]"` adds it to AV Lite), opens any version as an ordinary folder: programs read it as it is, only what they read is downloaded, and every byte is checked against the commit. It stays off until you enable it. It fits the tools you already use: `av migrate .` brings a project in with its history from Git, Git LFS, DVC, MLflow, Hugging Face and others, checks it file by file and signs a certificate of the result, without changing the source; **Git LFS, DVC and MLflow** can also keep their own commands and store in Aether-Vault; exports go back out to Git, DVC, Hugging Face, MLflow, a registry, a bucket or plain files; and the **Plugin Store** and training plugins (the latter in AV Main) connect frameworks, notebooks and pipelines. Throughput comes from a **C++17 core** that hashes multi-gigabyte files in parallel and splits safetensors into per-layer shards. Storage is **deduplicated by construction** — identical layers across fine-tune epochs and identical chunks across saves store once, locally and on the registry alike. In AV Main, the **FastAPI registry** serves any number of independent projects from a single Dockerized engine, backed by **PostgreSQL** Merkle trees and **RedisBloom** O(1) existence checks. Agents are first-class operators: stable **JSON envelopes**, a single-writer **Python SDK**, resumable **event streams**, and **.avh v2 context memory** so the next agent inherits intent without API calls. Start at [AGENTS.md](AGENTS.md). The pure decision logic (merge, policy and review gates, authorization, ignore rules, chunking, the audit chain and more) is specified in **Lean 4** and checked against the real Python and C++ on every test run; the website is at <https://leon1706-lol.github.io/Aether-Vault/> and the documentation under [/docs/](https://leon1706-lol.github.io/Aether-Vault/docs/).

<!-- AV:STATUS_START -->
| At a glance | Count | Where to look |
|---|---|---|
| Editions | AV Lite / AV Main, <!--fact:editions.lite_commands-->61<!--/fact--> Lite commands | [Editions](docs/reference/editions.md) |
| Commands / exit codes | <!--fact:cli.commands-->552<!--/fact--> / <!--fact:exit_codes.count-->22<!--/fact--> | [CLI reference](docs/reference/cli.md) |
| Published JSON schemas | <!--fact:schemas.count-->29<!--/fact--> | [JSON schemas](docs/reference/json-schemas.md) |
| Test files | <!--fact:tests.files-->404<!--/fact--> | [`tests/`](tests/README.md); test count and coverage are the badges above |
| Formal specs / theorems | <!--fact:formal.specs-->132<!--/fact--> / <!--fact:formal.theorems-->899<!--/fact--> | [`formal/`](formal/README.md) (Lean 4) |
| Fuzz targets | <!--fact:fuzz.targets-->42<!--/fact--> Python, plus C++ libFuzzer | [`fuzz/`](fuzz/) |
| Benchmarks | <!--fact:benchmarks.count-->9<!--/fact--> vs Git LFS, DVC, MLflow | [`BENCHMARKS.md`](development/BENCHMARKS.md) |
<!-- AV:STATUS_END -->

The numbers above are computed from the repository by `scripts/docs_facts.py`; a test fails if one goes stale.

## Headline features

| What | Try it |
|---|---|
| Start local with AV Lite: no server, no account, upgrade in place | `pip install aether-vault-lite` |
| Move an existing project with its history | `av migrate .` |
| A signed certificate of what a migration preserved | `av migrate certificate show ID` |
| Plugins, official and public | `av plugin search` |
| Keep using Git LFS, DVC or MLflow, stored in AV | `av bridge setup git-lfs` |
| Open a Hugging Face model as a folder | `av fs mount ./m --source hf://org/model@main` |
| Open any version as a folder (AV Driver) | `av fs mount ./data --repo . --ref main` |
| One commit for code, weights and data; offline-safe | `av commit -m "baseline" --metric val_loss=0.034` |
| Several accounts on one computer, each with a PIN | `av account create work` |
| A free shared project for three people on your own server | join code, then `av account add --url URL` |
| Optional cloud sync and backup (not open yet) | `av cloud on` |
| Ask about your history with your own AI key; every cited commit is checked | `av ask --setup claude` |
| Keep the objects in your own S3 or Azure bucket | `av storage connect` |
| Signed evidence pack of lineage, approvals and the audit chain | `av compliance export` |
| Undo a deletion | `av trash restore` |
| The vault-first desktop app, with the whole CLI | [desktop app](docs/guide/desktop-app.md) |

## Known Limitations

- **The paid plans are not on sale yet.** Payments were only tested against a stand-in, never a provider's sandbox or live API.
- **The Windows kernel driver is not released.** Windows only loads a signed driver, so it can ship only after a code-signing certificate has been bought and Microsoft has signed it. AV Driver mounts work without it.
- **AV Driver on other hardware:** macOS mounts are tested in CI only, never on a desk Mac, and AMD graphics loading has only run on the built-in Radeon of one Ryzen processor. See [all Driver limitations](docs/driver/limitations.md).
- **Some migration sources were never run against a live account:** Weights & Biases online, Comet, Neptune, the cloud ML platforms, GitHub, GitLab, Kaggle, CVAT servers and Pachyderm are tested with recorded answers. See [migration sources](docs/reference/migration-sources.md).
- **License** — PolyForm Noncommercial, so the OpenSSF Best Practices "FLOSS license" criterion is deliberately unmet.

## Table of Contents

- [Headline features](#headline-features)
- [Known Limitations](#known-limitations)
- [AV Lite](#av-lite)
- [AV Driver](#av-driver)
- [Migrate to Aether-Vault](#migrate-to-aether-vault)
- [Install](#install)
- [Quickstart](#quickstart)
- [Pricing](#pricing)
- [Architecture](#architecture)
- [Modules and documentation](#modules-and-documentation)
- [Framework Plugins](#framework-plugins)
- [Benchmark Comparison](#benchmark-comparison)
- [Formal Verification](#formal-verification)
- [Test Suite](#test-suite)
- [Low-memory mode](#low-memory-mode)
- [For Agents](#for-agents)
- [CLI Reference](#cli-reference)
<!-- AV:CLI_TOC_START -->
  - [General](#general)
    - [`av account`](#av-account)
    - [`av add`](#av-add)
    - [`av aero`](#av-aero)
    - [`av alerts`](#av-alerts)
    - [`av ask`](#av-ask)
    - [`av backend`](#av-backend)
    - [`av benchmark`](#av-benchmark)
    - [`av billing`](#av-billing)
    - [`av branch`](#av-branch)
    - [`av bridge`](#av-bridge)
    - [`av budget`](#av-budget)
    - [`av canary`](#av-canary)
    - [`av capabilities`](#av-capabilities)
    - [`av card`](#av-card)
    - [`av checkout`](#av-checkout)
    - [`av clone`](#av-clone)
    - [`av cloud`](#av-cloud)
    - [`av comment`](#av-comment)
    - [`av commit`](#av-commit)
    - [`av compare`](#av-compare)
    - [`av completion`](#av-completion)
    - [`av compliance`](#av-compliance)
    - [`av config`](#av-config)
    - [`av connection`](#av-connection)
    - [`av context`](#av-context)
    - [`av daemon`](#av-daemon)
    - [`av device`](#av-device)
    - [`av diff`](#av-diff)
    - [`av docs`](#av-docs)
    - [`av doctor`](#av-doctor)
    - [`av driver`](#av-driver)
    - [`av edition`](#av-edition)
    - [`av env`](#av-env)
    - [`av eval`](#av-eval)
    - [`av fetch`](#av-fetch)
    - [`av file`](#av-file)
    - [`av freeze`](#av-freeze)
    - [`av fs`](#av-fs)
    - [`av fsck`](#av-fsck)
    - [`av gc`](#av-gc)
    - [`av graph`](#av-graph)
    - [`av handoff`](#av-handoff)
    - [`av hardware`](#av-hardware)
    - [`av help`](#av-help)
    - [`av hold`](#av-hold)
    - [`av import-lightning`](#av-import-lightning)
    - [`av import-mlflow`](#av-import-mlflow)
    - [`av import-pytorch`](#av-import-pytorch)
    - [`av import-transformers`](#av-import-transformers)
    - [`av improver`](#av-improver)
    - [`av incident`](#av-incident)
    - [`av init`](#av-init)
    - [`av inspect`](#av-inspect)
    - [`av lessons`](#av-lessons)
    - [`av license`](#av-license)
    - [`av lineage`](#av-lineage)
    - [`av list-meta`](#av-list-meta)
    - [`av log`](#av-log)
    - [`av ls-files`](#av-ls-files)
    - [`av ls-tree`](#av-ls-tree)
    - [`av math`](#av-math)
    - [`av merge`](#av-merge)
    - [`av migrate`](#av-migrate)
    - [`av owner`](#av-owner)
    - [`av page`](#av-page)
    - [`av physics`](#av-physics)
    - [`av plan`](#av-plan)
    - [`av plugin`](#av-plugin)
    - [`av policy`](#av-policy)
    - [`av project`](#av-project)
    - [`av promote`](#av-promote)
    - [`av prove`](#av-prove)
    - [`av pull`](#av-pull)
    - [`av push`](#av-push)
    - [`av quant`](#av-quant)
    - [`av quiet`](#av-quiet)
    - [`av reflog`](#av-reflog)
    - [`av registry`](#av-registry)
    - [`av remote`](#av-remote)
    - [`av replay`](#av-replay)
    - [`av replay-actions`](#av-replay-actions)
    - [`av repro`](#av-repro)
    - [`av reset`](#av-reset)
    - [`av restore`](#av-restore)
    - [`av revert`](#av-revert)
    - [`av rm`](#av-rm)
    - [`av run`](#av-run)
    - [`av sandbox`](#av-sandbox)
    - [`av scheduler`](#av-scheduler)
    - [`av search`](#av-search)
    - [`av secrets`](#av-secrets)
    - [`av show`](#av-show)
    - [`av stash`](#av-stash)
    - [`av stats`](#av-stats)
    - [`av status`](#av-status)
    - [`av storage`](#av-storage)
    - [`av strategy`](#av-strategy)
    - [`av support`](#av-support)
    - [`av support-bundle`](#av-support-bundle)
    - [`av sweep`](#av-sweep)
    - [`av switch`](#av-switch)
    - [`av tag`](#av-tag)
    - [`av task`](#av-task)
    - [`av test`](#av-test)
    - [`av tools`](#av-tools)
    - [`av trash`](#av-trash)
    - [`av trial`](#av-trial)
    - [`av units`](#av-units)
    - [`av unstage`](#av-unstage)
    - [`av update`](#av-update)
    - [`av upgrade`](#av-upgrade)
    - [`av verify`](#av-verify)
    - [`av watch`](#av-watch)
    - [`av webui`](#av-webui)
  - [Enterprise and collaboration](#enterprise-and-collaboration)
    - [`av add-user`](#av-add-user)
    - [`av admin`](#av-admin)
    - [`av audit`](#av-audit)
    - [`av auth`](#av-auth)
    - [`av blackboard`](#av-blackboard)
    - [`av critique`](#av-critique)
    - [`av idp`](#av-idp)
    - [`av list-users`](#av-list-users)
    - [`av login`](#av-login)
    - [`av logout`](#av-logout)
    - [`av remove-user`](#av-remove-user)
    - [`av review`](#av-review)
    - [`av role`](#av-role)
    - [`av scim`](#av-scim)
    - [`av tenant`](#av-tenant)
    - [`av token`](#av-token)
    - [`av user`](#av-user)
    - [`av webhooks`](#av-webhooks)
    - [`av whoami`](#av-whoami)
<!-- AV:CLI_TOC_END -->
- [Release Process](#release-process)
- [Roadmap](#roadmap)

## AV Lite

AV Lite keeps versions of models, datasets and code on your own computer, with no server, account or background service.

```bash
pip install aether-vault-lite
```

It includes add, commit with metrics, history, branches, tags, merge, artifact comparison, restore, integrity check,
local cleanup, push/pull/fetch/clone, the Python SDK and JSON output. The registry server, research tools, runs,
policies and enterprise administration stay in AV Main: `av edition --set main` adds them, and your repository does not
change. Guide: [`docs/lite/`](docs/lite/index.md). Full command split: [Editions](docs/reference/editions.md).

---

## AV Driver

An optional part that shows any version as an ordinary folder. Programs read it like any other files; only what is read is
downloaded, and every byte is checked against the commit. It stays off until you enable it, uses no memory when nothing is
mounted, and `av driver off` switches it off completely.

| Command | AV Lite | AV Main | AV Driver |
|---|---|---|---|
| `pip install aether-vault-lite` | yes | no | no |
| `pip install "aether-vault-lite[driver]"` | yes | no | yes |
| `pip install aether-vault` | yes | yes | yes, inactive |
| `pip install "aether-vault[all]"` | yes | yes | yes, with the compute and container extras |

```bash
av driver enable fs
av fs mount ./data --repo . --ref main
av fs unmount ./data
```

| Platform | Mounts through | State |
|---|---|---|
| Windows | Dokany, or Projected File System (read-only) | tested |
| Linux | FUSE; optional GPL-2.0 kernel module | tested |
| macOS | macFUSE or FUSE-T | tested in CI |

Limits: AMD loading has only run on a built-in Radeon, the Windows filter driver is not released, and agent rules cannot stop a program of
your own user from opening a mounted folder. Guide: [`docs/driver/`](docs/driver/index.md).

---

## Migrate to Aether-Vault

AV reads a project from another tool, shows a plan, copies it with its history and checks every file. The source is only
read, the whole of it is in AV Lite, and no server or account is needed.

```bash
pip install aether-vault-lite
av migrate ./my-project        # detect, plan, ask, move
av migrate report ID           # what was kept, converted or left out
```

Sources include Git (with Git LFS and git-annex), DVC, lakeFS, MLflow, Weights & Biases, ClearML, Comet, TensorBoard,
Hugging Face, OCI registries, buckets, Delta Lake and Iceberg tables, Label Studio, CVAT, Ollama and the cloud ML
platforms. Every source, what comes over and how it was tested: [migration sources](docs/reference/migration-sources.md).
The cloud platforms and some services were tested with recorded answers, not with a live account.

Not carried over: permissions (AV Main suggests roles, an administrator applies them), live dashboards, and workflows as
running pipelines. Guide: [first migration](docs/integrations/migrate.md) · [Plugin Store](docs/integrations/store.md).

---

## Install

```bash
pip install aether-vault-lite                                 # AV Lite: local, no server
pip install aether-vault                                      # AV Lite + AV Main + AV Driver: registry, research, enterprise
pip install "aether-vault[all]"                               # everything, with all integrations
pip install "aether-vault-lite[migration]"                    # AV Lite with every migration source
docker pull ghcr.io/leon1706-lol/aether-vault-engine:latest   # engine image (registry + dashboard)
docker pull 12leon/aether-vault-engine:latest                 # same image on Docker Hub
```

| Requirement | Notes |
|---|---|
| Python 3.11+ | for the `av` CLI |
| Docker + Compose | only for AV Main's local registry and Web UI; `av init` detects it |
| C++ build tools + CMake | only if pip builds from source (no prebuilt wheel for your platform) |

Upgrading from 1.13 or older: remove the old package once with `pip uninstall -y aether-vault`, then
`pip install aether-vault`. If `av` stopped working after an upgrade:
`pip install --force-reinstall --no-deps aether-vault-lite`.

Development install:

```bash
git clone https://github.com/leon1706-lol/Aether-Vault
cd Aether-Vault
pip install -e packaging/aether-vault-plugin-sdk   # AV Lite requires it
pip install -e .[dev]
pip install --no-deps -e packaging/aether-vault   # makes it AV Main
```

## Quickstart

AV Lite, no server:

```bash
pip install aether-vault-lite
av init
av add train.py model.safetensors
av commit -m "baseline" --metric val_loss=0.034
av log
av remote add origin https://registry.example.com   # later, if you want a copy elsewhere
av push
```

With AV Main, `av init --mode local` also starts a registry and web dashboard on this computer:

```bash
av init --mode local --yes --no-repl              # anonymous local repository
av add train.py model.safetensors                 # stage code and weights together
av commit -m "baseline" --metric val_loss=0.034   # one atomic commit; offline-safe
av push                                           # drain to the registry (queues if unreachable)
```

- `av init` without flags lets you pick Local or Enterprise and opens an interactive shell.
- Every command also works as a one-off outside the shell.
- Full walkthrough: [`docs/getting-started/first-repo.md`](docs/getting-started/first-repo.md). Everything else is on the [documentation site](https://leon1706-lol.github.io/Aether-Vault/docs/).

## Pricing

Self-hosting for yourself, research, education and companies of up to three people is free; see [licensing](docs/legal/licensing.md) and the [decision record](LICENSING.md).
The paid plans are **not open yet**. Join the waitlist through the
[discussions](https://github.com/leon1706-lol/Aether-Vault/discussions).

<!-- AV:PRICING_START -->
| Plan | Per month, net | Users | Cloud storage | Support answers within |
|---|---|---|---|---|
| Private | free | 1 | your own | community |
| Cooperation | free | 3 | your own | community |
| Pro | €8 | 1 | 100 GB | 3 business days |
| Team | €15 per user | up to 5 | 250 GB per user | 2 business days |
| Enterprise | €499 | 10 included, then €29 each | 5 TB | 1 business day |
| Enterprise+ | from €2,990 | unlimited | 20 TB | by contract |

VAT is added on top. Extra storage costs €0.03 per GB a month, only after you agree and set a monthly maximum. A 14-day Team trial (5 users, 25 GB) needs no payment data. The first 50 paying customers get 30% off Pro, Team, Enterprise.
<!-- AV:PRICING_END -->

Details: [pricing](docs/pricing.md).

## Architecture

What happens on your machine (the registry, sync and release flow is diagrammed in [`docs/guide/remotes-and-sync.md`](docs/guide/remotes-and-sync.md)):

```mermaid
graph TD
    Plugins("av_plugins<br>(Lightning · Transformers · vanilla PyTorch callbacks)")
    CLI("av_cli<br>(version control · sync · run/env/policy · research toolkit ·<br>edition/upgrade/fsck · registry/audit/admin · RSI control plane · dev tools)")
    Engine("av_engine<br>(the vault: staging · the one commit writer · the one restore path ·<br>offline queue · sync · registry client)")
    CPP("aether_core (C++)<br>(splits safetensors, CDC-chunks checkpoints,<br>hashes in parallel — AV_THREADS/--threads)")
    LocalDAG(".av/<br>(commits · branch refs · Merkle index · pointers)")
    PendingQ("pending_push queue<br>(.av/pending_push — offline-resilient commits)")
    WebUI("Web UI<br>(dashboard · commits · branches · metrics · storage · weight diff)")
    Vault("Obsidian Vault<br>(av graph · av handoff → Markdown notes)")
    Daemon("av daemon<br>(auto-spawned warm process, Unix socket / named pipe,<br>HMAC-token auth)")

    Plugins -- "drive in-process" --> CLI
    CLI -- "every repository operation" --> Engine
    Engine -- "reads and hashes files" --> CPP
    Engine -- "stages, restores, repairs, stashes" --> LocalDAG
    Engine -- "queues commits when unreachable" --> PendingQ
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
| `python/av_cli/` | The `av` CLI: commands, output and the command frame | [README](python/av_cli/README.md) |
| `python/av_core/` | The base layer every package shares: object codec, canonical bytes, signing, path and ref rules, audit chain; imports nothing else of AV | [README](python/av_core/README.md) |
| `python/av_engine/` | The vault on this computer, used by the CLI and the SDK: index, object store, staging, commit, restore, offline queue, sync and the registry client | [README](python/av_engine/README.md) |
| `python/av_areas/` | Every feature, one folder per area, declared in its `area.py` (filled step by step in v1.17) | [README](python/av_areas/README.md) |
| `python/av_server/` | FastAPI CAS registry (PostgreSQL + RedisBloom) | [README](python/av_server/README.md) |
| `python/av_plugins/` | Training, notebook and pipeline plugins that commit by themselves | [README](python/av_plugins/README.md) |
| `python/av_integrations/` | Migration engine, source adapters, bridges, Plugin Store client | [docs](docs/integrations/index.md) |
| `packaging/aether-vault-plugin-sdk/` | The Apache-2.0 plugin SDK and template | [README](packaging/aether-vault-plugin-sdk/README.md) |
| `store/` | The public plugin index | [README](store/README.md) |
| `integrations/` | GitHub Action, GitLab template, Grafana and Prometheus files | [README](integrations/README.md) |
| `packaging/aether-vault/` | The `aether-vault` package: AV Main's dependencies and the `av_main` marker | [README](packaging/aether-vault/README.md) |
| `docs/lite/` | AV Lite guide | [index](docs/lite/index.md) |
| `src/` | C++17 core (`aether_core`): hashing, safetensors split, CDC chunker | [README](src/README.md) |
| `tests/` | 9,047-test suite across 403 files | [README](tests/README.md) |
| `webui/` | Next.js dashboard incl. Weight Diff, Playwright E2E | [README](webui/README.md) |
| `desktop/` | Tauri desktop app around the web UI, self-updating from GitHub Releases | [README](desktop/README.md) |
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

The MkDocs site at <https://leon1706-lol.github.io/Aether-Vault/docs/> is built from [`docs/`](docs/README.md) on every green `master` run. Preview locally with `python scripts/build_docs.py && mkdocs serve`.

---

## Framework Plugins

Auto-commit checkpoints during training; each callback commits with the step/epoch as message, attaches numeric metrics and flushes a final `av push`. They need AV Main. To bring earlier work in, use [`av migrate`](#migrate-to-aether-vault).

| Plugin | Modules of `av_plugins` |
|---|---|
| Training | `lightning`, `transformers`, `pytorch`, `keras`, `jax`, `accelerate`, `peft`, `trl` |
| Models | `sklearn`, `xgboost`, `lightgbm` |
| Notebooks and pipelines | `jupyter`, `airflow`, `prefect`, `dagster`, `ray` |
| Other trackers side by side | `trackers` (`link_run()`) |

Each has an install extra of the same name, except `trackers`. Guide: [framework plugins](docs/guide/plugins.md).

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
| 1 | Hashing Throughput at Scale | ~6.3–33x faster than Git LFS | 4 GOOD; measured against DVC, Git LFS |
| 2 | Safetensors Layer-Dedup Storage Savings | **63% smaller** than Git LFS | 1 GOOD; measured against DVC, Git LFS, MLflow |
| 3 | Commit + Push Latency, End-to-End | ~1.8–6.6x faster than the best competitor | 4 GOOD; measured against DVC, Git LFS, MLflow |
| 4 | No-Op status/add Speed at Scale | ~1–1.2x faster than Git LFS | 2 OK; measured against DVC, Git LFS |
| 5 | Cold Clone / First Pull Time | ~2.4x faster than DVC | 1 GOOD; measured against DVC, Git LFS |
| 6 | Partial-Checkpoint Fetch (Layer-Level Pull) | faster on 1 of 2 operations; slowest: fetch whole checkpoint (Python API) ~1.2x slower than MLflow; fetch single layer: unique capability (31 ms) | 1 GOOD · 1 OK; measured against DVC, Git LFS, MLflow |
| 7 | Storage Footprint Over N Versions | **63% smaller** than Git LFS | 5 GOOD · 1 OK; measured against DVC, Git LFS, MLflow |
| 8 | Concurrent Multi-User Push Throughput | Aether-only (35 ms / 8 concurrent pushes) | no competitor primitive |
| 9 | Garbage Collection Throughput | Aether-only (308 ms / gc after 20 objects) | no competitor primitive |
<!-- AV:BENCH_TABLE_END -->

- Method, raw numbers and the rating legend: [`development/BENCHMARKS.md`](development/BENCHMARKS.md) (native launcher + warm daemon) and `development/BENCHMARKS-cold.md` (`--no-daemon`).
- Where to download a fresh capture: [`benchmarks/README.md`](benchmarks/README.md#where-a-real-capture-actually-runs-v161).

---

## Formal Verification

- The pure decision logic is modeled in Lean 4 + Mathlib under [`formal/`](formal/README.md): <!--fact:formal.specs-->132<!--/fact--> specs, <!--fact:formal.theorems-->899<!--/fact--> theorems.
- A function inventory classifies every top-level function as modeled or explained; generated cases run against the real Python and C++.
- `av prove` builds the specs; `av test --formal` runs the differential, drift, no-`sorry` and inventory tests without Lean.
- What covers what: [`development/verification.md`](development/verification.md).

---

## Test Suite

The full suite (`av test` or `pytest tests/ -q`) runs 9,047 tests across 403 files: CLI, C++ bindings, live registry, plugins, webui logic and the RSI control plane. A plain `av test` keeps these counts in sync; the test and coverage badges are fed by CI.

| Test type | What it checks | Run | In CI |
|---|---|---|---|
| Unit and integration | CLI, SDK, server, plugins, C++ core | `av test` | `test`, `test-linux`, `plugin-tests`, `server-tests` |
| Contract | envelopes, schemas, exit codes, no human text in JSON mode | `pytest tests/test_contract_matrix.py` | `contract-matrix` |
| Property (hypothesis) | invariants over generated inputs | `av test --properties` | `test-linux` (`HYPOTHESIS_PROFILE=ci`) |
| Stateful | randomized command sequences against a model | `pytest tests/test_stateful_repo.py` | `test-linux` |
| Fuzz | parsers and guards on arbitrary bytes | `python fuzz/run_fuzz.py --list` | `fuzz.yml` |
| Mutation and boundary | the tests notice a changed operator | `python scripts/mutation_check.py` | `mutation.yml` |
| Formal differential | real code against the Lean models | `av test --formal` | `formal.yml`, `linux-small` |
| Sanitizers | the native core under ASan, UBSan, TSan | `AV_SANITIZE=address,undefined pip install -e .` | `cpp-sanitizers` |
| Memory and performance | RSS budgets, benchmarks | `av test --lowmem`, `av benchmark` | `windows-install`, `benchmarks.yml` |
| Web UI | Vitest unit tests, Playwright end to end | `cd webui && npm test` | `webui-tests`, `webui-e2e` |
| Drills | chaos, HA, disaster recovery, rollback, migrations | `scripts/*_drill.*` | `chaos-drills`, `ha-drill`, `migrations-drill`, `nightly.yml` |
| Repo guards | links, facts, module-has-test, CI map, badges | `av test --meta` | `checks` |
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

1. **JSON envelopes + exit codes** — `av --output json <cmd>` emits `{"ok": true, "data": {…}, "error": null, "meta": {"command": "…"}}`; failures set `ok:false` with an `error.code` and exit codes 10–31 ([table](docs/agents/for-agents.md)).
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
| Repository | `init` `status` `config` `add` `file` `unstage` `rm` `restore` `stash` `ls-files` `ls-tree` | [concepts](docs/guide/concepts.md) · optional [compression](docs/guide/storage.md) (`--compress`) |
| History | `commit` `log` `show` `diff` `branch` `switch` `checkout` `stash` `merge` `revert` `reset` `reflog` `tag` | [branching](docs/guide/branching-and-merging.md) |
| Sync | `push` `pull` `fetch` `clone` `remote` `gc` | [remotes and sync](docs/guide/remotes-and-sync.md) |
| Runs and lineage | `run` `env` `context` `handoff` `watch` `list-meta` `graph` | [runs](docs/guide/runs-and-lineage.md) |
| Policy and trust | `policy` `promote` `registry` `audit` `webhooks` `auth` `verify` | [policies](docs/guide/policies-and-promotion.md) |
| Research toolkit | `inspect` `units` `sweep` `compare` `card` `repro` `migrate` `hardware`, heads `aero` `physics` `math` `quant` | [research toolkit](docs/guide/research-toolkit.md) |
| RSI control plane | `improver` `canary` `freeze` `incident` `eval` `task` `plan` `budget` `scheduler` `review` `critique` `lineage` `search` `strategy` `lessons` `blackboard` `sandbox` `replay-actions` `tools` | [RSI guide](docs/agents/rsi-operator-guide.md) |
| Enterprise | `tenant` `user` `role` `token` `login` `logout` `whoami` `idp` `scim` `admin backup` | [operator guide](docs/operations/enterprise-operator-guide.md) |
| Plugins | `import-lightning` `import-transformers` `import-mlflow` `import-pytorch` | [plugins](docs/guide/plugins.md) |
| Accounts and plans | `account` `trial` `billing` `license` `device` `cloud` `support` | [accounts](docs/guide/accounts.md) |
| Teamwork | `comment` `alerts` `project` `trash` `page` `stats` `ask` `compliance` `storage` | [teamwork](docs/guide/teamwork.md) |
| Owner | `owner` | [owner and admin guide](docs/operations/owner-guide.md) |
| Tooling | `daemon` `doctor` `update` `webui` `backend` `completion` `help` | [daemon](docs/guide/daemon.md) |
| Development only | `test` `prove` `benchmark` | [testing](docs/testing/testing.md) |

- **Daemon**: auto-spawned per repo by default; serves hot commands from a warm process with identical output. `AV_NO_DAEMON=1` disables it.
- **`av test`**: `--formal`, `--meta`, `--properties`, `--impacted`, `--new`, `--where MODULE`, `--repeat N`, `--lowmem`, `--webui`, `--cov`.
- **`av benchmark`**: `--only NAME`, `--vs TOOL`, `--markdown PATH`, `--save-json PATH`, `--baseline PATH`, `--no-daemon`, `--lowmem`.

<!-- AV:CLI_START -->
### General

#### `av account`

```text
av account [OPTIONS] COMMAND [ARGS]...
```

Accounts on this computer.

- **`add`:** Sign in to a server and remember the account.
- **`create`:** A private account that lives only on this computer (no server, no email).
- **`list`:** Show every account and which one is active.
- **`lock`:** Block online access until the PIN is entered.
- **`pin`:** Set or change the four-digit PIN (AV_PIN, and AV_OLD_PIN when changing).
- **`remove`:** Sign out and forget an account.
- **`stay-signed-in`:** "on": stay signed in on this computer.
- **`unlock`:** Unlock with the PIN (AV_PIN or a prompt).
- **`use`:** Make NAME the active account.

#### `av add`

```text
av add [OPTIONS] [PATHS]...
```

Add files (or directories) to the staging index.

#### `av aero`

```text
av aero [OPTIONS] COMMAND [ARGS]...
```

Aerospace: ISA atmosphere, non-dimensional numbers, simulation-case indexing.

- **`isa`:** ISA 1976 atmosphere at ALTITUDE (-5 km to 86 km).
- **`nondim`:** Reynolds, Mach and dynamic pressure of a flow (plus Knudsen with --mean-free-path).
- **`sim`:** Index a simulation case: solver, mesh, boundary conditions and residuals, written to .av-sim.json.

#### `av alerts`

```text
av alerts [OPTIONS] COMMAND [ARGS]...
```

Alerts by email, Slack or Teams.

- **`add`:** Add a rule.
- **`list`:** Every rule of this workspace.
- **`remove`:** Delete a rule.
- **`test`:** Send a test message through a rule.

#### `av ask`

```text
av ask [OPTIONS] [QUESTION]
```

Ask about your history: "av ask 'why did val_loss jump?'". Off until set up. Never sends files.

#### `av backend`

```text
av backend [OPTIONS] COMMAND [ARGS]...
```

Control the local registry backend (the Docker stack) and the desktop app's auto-start.

- **`autostart`:** Turn the desktop app's automatic backend start on or off (shared with its Backend menu).
- **`logs`:** The last log lines of the backend or one service.
- **`restart`:** Stop and start the backend or one service.
- **`start`:** Start the backend, or one service of it.
- **`status`:** Show whether the backend answers, whether Docker is usable and which services run.
- **`stop`:** Stop the backend or one service (containers and data are kept).

#### `av benchmark`

```text
av benchmark [OPTIONS]
```

(Development only) Run cross-tool benchmark comparisons against DVC, Git LFS, and MLflow.

#### `av billing`

```text
av billing [OPTIONS] COMMAND [ARGS]...
```

Subscription, users and storage limit.

- **`cancel`:** End the subscription with the paid month.
- **`portal`:** Invoices and payment method at the provider.
- **`program`:** Apply for the academic (50% off Team) or startup (50% off Enterprise) discount.
- **`referral`:** Your code: a friend's first paid month earns you both one free month.
- **`service`:** Ask for a migration, onboarding or workshop; it is invoiced separately.
- **`status`:** Plan, users, storage and the monthly price.
- **`storage-limit`:** Agree to pay for extra storage up to AMOUNT euros a month, or `off`.
- **`upgrade`:** Buy PLAN, or move an existing subscription to it.
- **`users`:** Pay for COUNT users.

#### `av branch`

```text
av branch [OPTIONS] [NAME] [TARGET]
```

List branches, create one, `-d NAME` to delete one, or `delete NAME --remote`.

#### `av bridge`

```text
av bridge [OPTIONS] COMMAND [ARGS]...
```

Git LFS, DVC and MLflow storing in AV: setup, serve, status, remove.

- **`lfs-agent`:** Run by git-lfs, not by hand.
- **`remove`:** Put the tool's settings back.
- **`serve`:** The local server DVC pushes to and pulls from.
- **`setup`:** Store the files of TOOL in AV.
- **`status`:** What this project's tools store in AV.

#### `av budget`

```text
av budget [OPTIONS] COMMAND [ARGS]...
```

Compute/storage/step quotas, scoped to a run or a whole lineage.

- **`attach`:** 
- **`consume`:** Record spend against BUDGET_ID.
- **`set`:** Create a budget account for SCOPE_REF (a run id, or a lineage root run id).
- **`show`:** 

#### `av canary`

```text
av canary [OPTIONS] COMMAND [ARGS]...
```

Capability canaries: fixed checks that must not regress before an improver promotes.

- **`list`:** List locally registered canary suites.
- **`register`:** Register NAME as a canary suite loaded from FILE (JSON: {"checks": [...]}).
- **`run`:** Evaluate NAME's checks against HEAD's metrics and report the result to the registry.
- **`status`:** Show the most recent canary result for an improver version.

#### `av capabilities`

```text
av capabilities [OPTIONS]
```

Show what can be used here, in four layers: installed software, repository, remote server and account. Installing AV Main does not by itself give an account permission to use every hosted service.

#### `av card`

```text
av card [OPTIONS] COMMAND [ARGS]...
```

Model and data cards generated from the vault's own records.

- **`data`:** Data card for REF (default HEAD): files, shapes, dtypes, row counts.
- **`model`:** Model card for REF (default HEAD): metrics, parameter counts, environment, code.

#### `av checkout`

```text
av checkout [OPTIONS] [TARGET]
```

Checkout a branch or a specific commit hash.

#### `av clone`

```text
av clone [OPTIONS] PROJECT [DIRECTORY]
```

Clone an existing project from a registry into a new directory. Downloads the project's full commit history and materializes the default branch's tip; the cloned repo inherits the source project's identity, so pushes from either copy land in the same project.

#### `av cloud`

```text
av cloud [OPTIONS] COMMAND [ARGS]...
```

Cloud sync for this repository.

- **`off`:** Stop uploading.
- **`on`:** Keep a copy of this repository's commits in the cloud.
- **`status`:** Whether sync is on and what still waits for upload.
- **`sync`:** Upload everything the cloud does not have yet.

#### `av comment`

```text
av comment [OPTIONS] COMMAND [ARGS]...
```

Comments on commits, runs and promotions.

- **`add`:** Say something about TARGET (a commit hash, run id or promotion event id).
- **`feed`:** What happened in this project lately.
- **`list`:** Open comments, of TARGET or of this project.
- **`resolve`:** Mark a comment as dealt with.

#### `av commit`

```text
av commit [OPTIONS]
```

Record staged changes to the repository with optional tags and metrics.

#### `av compare`

```text
av compare [OPTIONS] COMMAND [ARGS]...
```

Compare runs or commits: one column each, metric deltas against the first.

- **`commits`:** Compare the metrics recorded on commits (HEAD, HEAD~2, a branch or a hash prefix).
- **`runs`:** Compare RUN_IDS (sweep trials, local runs, or registry runs).

#### `av completion`

```text
av completion [OPTIONS] {bash|zsh|fish|powershell}
```

Print the tab-completion script for SHELL (e.g. `eval "$(av completion bash)"`).

#### `av compliance`

```text
av compliance [OPTIONS] COMMAND [ARGS]...
```

Evidence for auditors (Enterprise). Evidence, not a certification.

- **`export`:** Download the signed pack: audit trail, lineage, approvals, access list and a summary.
- **`verify`:** Check a pack without any server.

#### `av config`

```text
av config [OPTIONS] [VALUE]
```

Set the LFS threshold in MB, the remote registry URL, the project name and/or object compression.

#### `av connection`

```text
av connection [OPTIONS] COMMAND [ARGS]...
```

Sign-ins to other systems: add, import, list, show, test, remove.

- **`add`:** Store a connection under NAME.
- **`import`:** Use a sign-in another tool already keeps on this PC.
- **`list`:** Every connection, without secrets.
- **`remove`:** Forget a connection.
- **`show`:** One connection, without its secret.
- **`test`:** Can the secret be read, is the address allowed, does it answer? The sign-in itself is checked at first use.

#### `av context`

```text
av context [OPTIONS] COMMAND [ARGS]...
```

Agent context memory: notes, validation, diffing, and export of the .avh.

- **`diff`:** Diff the current .avh v2 document against a previous one (sections + notes + metrics).
- **`export`:** Export the current .avh v2 document (freshly built).
- **`note`:** Append an immutable note to the repo's agent memory.
- **`search`:** Search context-memory notes by substring.
- **`show`:** Print all remembered notes, oldest first.
- **`validate`:** Structurally validate handoff.avh against the v2 shape.

#### `av daemon`

```text
av daemon [OPTIONS] COMMAND [ARGS]...
```

Manage the optional `av` background daemon (opt-in; off by default).

- **`restart`:** Stop then start the daemon for the current repo.
- **`start`:** Start the daemon for the current repo, if one isn't already running.
- **`status`:** Show whether a daemon is running for the current repo.
- **`stop`:** Stop the daemon running for the current repo, if any.

#### `av device`

```text
av device [OPTIONS] COMMAND [ARGS]...
```

This computer.

- **`id`:** The two keyed hashes used for the trial and for device-bound licenses.

#### `av diff`

```text
av diff [OPTIONS] [[A] B] [-- PATHS...]
```

Compare two commits: `av diff` (HEAD with its parent), `av diff B` (B with its parent), `av diff A B`, optionally limited to `-- PATHS`.

#### `av docs`

```text
av docs [OPTIONS] COMMAND [ARGS]...
```

Docs maintenance (source checkout only).

- **`sync`:** Refresh every stale number in the docs from the repo (facts, CLI reference, benchmark tables).

#### `av doctor`

```text
av doctor [OPTIONS]
```

Diagnose common repo and environment problems. Read-only by default; pass --fix to repair what's safely recoverable, or --fix --dry-run to preview.

#### `av driver`

```text
av driver [OPTIONS] COMMAND [ARGS]...
```

Optional AV Driver: open any version as a folder, with a shared verified cache. Off until you enable it.

- **`access`:** What each agent may do.
- **`agent`:** Agents that may use mounts, each with its own token.
- **`benchmark`:** Read the same data five ways: local files, SDK, full download, mount with an empty and with a warm cache.
- **`cache`:** The verified object cache.
- **`capabilities`:** What AV Driver can do here, by layer: the Driver, the edition, this repository and its remote.
- **`configure`:** Choose a profile or set single limits.
- **`container`:** A version inside a Docker or Podman container.
- **`disable`:** Disable the named modules, or all of AV Driver without names.
- **`doctor`:** Check this machine in seven areas (repository, remote, permissions, cache, filesystem adapter, versions, storage...
- **`enable`:** Enable AV Driver, or only the named modules.
- **`explorer`:** Entries in the file manager's right-click menu (opt-in, only for you).
- **`fabric`:** One cache across a group of computers.
- **`fs`:** How the filesystem part sees stored files.
- **`hardware`:** Show this machine's processor, memory and graphics card, and what AV Driver uses them for.
- **`install`:** Install AV Driver.
- **`job`:** Sealed job inputs: pin the exact files, run against them, and check afterwards what was read.
- **`kernel`:** The optional Linux module that reads finished files straight from disk (GPL-2.0, packaged apart).
- **`kubernetes`:** Versions as volumes (CSI driver; installed with the chart deploy/helm/av-csi).
- **`learn`:** Fetch ahead what a workload read last time.
- **`logs`:** Show the end of the runtime's log.
- **`metrics`:** Numbers for operators in Prometheus form.
- **`model`:** Models that running programs keep on the graphics card (sessions opened with a name).
- **`modules`:** List the modules and whether each is enabled.
- **`off`:** Switch AV Driver off completely: nothing runs, nothing uses memory, until 'av driver on'.
- **`on`:** Switch AV Driver on again; the earlier modules and settings come back.
- **`open`:** Fetch the file (or tensor) an av:// address names, verified, without a mount.
- **`peer`:** Share verified pieces with your own computers.
- **`policy`:** The company's rules for mounts of the registry (`av policy company set` changes them).
- **`repair`:** Re-check the cache and mounted repositories and repair what is damaged.
- **`resolve`:** Say what an av:// address names, pinned to its commit.
- **`restart`:** Stop the runtime and start it again.
- **`safe-mode`:** Safe mode starts after three crashes in ten minutes: mounts are read-only and optional parts stay off.
- **`start`:** Start the runtime now.
- **`status`:** Show whether AV Driver is installed, active or switched off.
- **`stop`:** End the runtime.
- **`uninstall`:** Remove AV Driver's settings and state.
- **`workload`:** Named workloads and their limits; a mount with --workload NAME takes them.

#### `av edition`

```text
av edition [OPTIONS]
```

Show which edition is in effect (AV Lite or AV Main), or switch it. Repositories are never converted.

#### `av env`

```text
av env [OPTIONS] COMMAND [ARGS]...
```

Environment snapshots and replay recipes for runs/commits.

- **`replay`:** Print (or execute) the reproduction recipe for TARGET (a run id, commit hash, or snapshot id) — or the latest local...
- **`snapshot`:** Capture the current environment into the repo (.av/env_snapshot.json + CAS).

#### `av eval`

```text
av eval [OPTIONS] COMMAND [ARGS]...
```

Task/eval registry: frozen suites, the held-out vault, blind scoring, adapters.

- **`adapter`:** External eval adapters: subprocess contract, JSON stdin -> JSON stdout.
- **`freeze`:** Freeze SUITE_ID — no route may mutate it again (todo.md B.7).
- **`list`:** 
- **`register`:** Register NAME as an eval suite loaded from FILE.
- **`results`:** 
- **`reveal`:** 
- **`score`:** Record a score against SUITE_ID — requires the `scorer` scope server-side.
- **`show`:** 

#### `av fetch`

```text
av fetch [OPTIONS] [PATHS]...
```

Download the objects one or more tracked paths need at HEAD into `.av/objects`, without touching the working tree. Warms the local object store before an offline session, or fetches just one named layer of a large layer-split checkpoint -- `checkout`/`stash pop`/`merge` already do this transparently as needed, so `fetch` is for pre-staging bytes ahead of time, not a prerequisite for them.

#### `av file`

```text
av file [OPTIONS]
```

Generate scaffold files (.avignore, .avattributes) in the repo root.

#### `av freeze`

```text
av freeze [OPTIONS] [COMMAND] [ARGS]...
```

Global per-project kill-switch: freeze to stop all writes except rollback.

- **`off`:** Unfreeze the project.
- **`on`:** Freeze the project: only reads and rollback remain permitted.
- **`status`:** Show whether this project is frozen.

#### `av fs`

```text
av fs [OPTIONS] COMMAND [ARGS]...
```

Mount a version of a repository as a folder (AV Driver).

- **`adopt`:** Commit a data folder (`fs mount --source`) into a repository.
- **`commit`:** Turn an overlay's changes into one commit; the overlay then starts clean on it.
- **`diff`:** List what an overlay has added, changed and removed since it was mounted.
- **`discard`:** Throw away an overlay's changes.
- **`mount`:** Mount a version of a repository (or other data) at PATH, as an ordinary folder.
- **`mounts`:** List the mounts that are active now.
- **`plan`:** Say what a mount or warm-up would download; nothing is fetched.
- **`provenance`:** Show which commit and pieces a mounted file came from, and which were verified.
- **`receipt`:** Write down what a mount served: `av fs receipt PATH`, or check one: `av fs receipt verify FILE`.
- **`refresh`:** Look the ref (or the source's listing) up again.
- **`restore-point`:** Earlier states of an editable folder: a mount in overlay or checkpoint mode.
- **`status`:** Show one mount, or all of them.
- **`sync`:** Commit and send what a write-back mount holds, now.
- **`unmount`:** Unmount a mount (by path, name or id).
- **`why`:** Explain the last slow reads of a mounted file.

#### `av fsck`

```text
av fsck [OPTIONS]
```

Verify local objects, commits, branches and tags. Exit 26 when something is damaged or missing.

#### `av gc`

```text
av gc [OPTIONS]
```

Delete unused data. --local cleans this repository (try --local --dry-run first: it deletes nothing); without it, the remote registry's storage is collected (AV Main).

#### `av graph`

```text
av graph [OPTIONS]
```

Generate or update a markdown vault of code dependencies for Obsidian.

#### `av handoff`

```text
av handoff [OPTIONS] [COMMAND] [ARGS]...
```

Generate (or update) a .avh agent handoff snapshot and a Markdown log entry in Aether-Handoff/.

- **`init`:** Create the Aether-Handoff/ folder structure without generating a snapshot.
- **`log`:** List all handoff snapshots in chronological order.
- **`show`:** Print a previously generated handoff Markdown note.

#### `av hardware`

```text
av hardware [OPTIONS] COMMAND [ARGS]...
```

What this machine can do, and the performance profile that suits it.

- **`profile`:** Show the active performance profile and its values, or switch it with --set.
- **`show`:** CPU, RAM, GPU, torch, Docker and SHA-256 backend, with hints for any gap.
- **`verify`:** The arrival proof: SHA backends agree, CUDA works, a GPU matmul matches the CPU's.

#### `av help`

```text
av help [OPTIONS] [COMMAND]...
```

Show help for COMMAND (and subcommand), or the command list.

#### `av hold`

```text
av hold [OPTIONS] COMMAND [ARGS]...
```

Legal hold: protect a project's data from deletion.

- **`list`:** The holds of this workspace.
- **`release`:** Release the hold on PROJECT.
- **`set`:** Hold PROJECT (name or id).
- **`show`:** The hold history of PROJECT.

#### `av import-lightning`

```text
av import-lightning [OPTIONS] CHECKPOINT_PATH
```

Backfill a pre-existing PyTorch Lightning checkpoint not captured live by the callback.

#### `av import-mlflow`

```text
av import-mlflow [OPTIONS] RUN_ID
```

Import an existing MLflow run's artifacts and metrics as a new Aether-Vault commit.

#### `av import-pytorch`

```text
av import-pytorch [OPTIONS] CHECKPOINT_PATH
```

Backfill a pre-existing vanilla PyTorch checkpoint not captured live by AetherVaultCheckpointer.

#### `av import-transformers`

```text
av import-transformers [OPTIONS] CHECKPOINT_DIR
```

Backfill a pre-existing HuggingFace Transformers checkpoint directory.

#### `av improver`

```text
av improver [OPTIONS] COMMAND [ARGS]...
```

Versioned improver artifacts (agent code/prompts/tools/policy) + self-edit lifecycle.

- **`apply`:** Apply an APPROVED change set: mints the next improver version (parented on the change set's improver_id) and marks...
- **`current`:** Show the locally active improver version id, if any.
- **`init`:** Register the FIRST improver version (no parent, no files) — a baseline root to build lineage from.
- **`lineage`:** Walk one improver version's parent chain.
- **`list`:** List improver versions known to the registry.
- **`policy`:** Improver-gate rules for `av improver promote` (sibling of `av policy`, which gates the MODEL — see module docstring...
- **`promote`:** Dual-gate promotion for the IMPROVER (not the model — see plain `av promote`): evaluates `.av/improver_policy.json`'s...
- **`propose`:** Submit a structured self-edit proposal: diff + rationale + predicted risk.
- **`register`:** Register a new improver version from the given code/prompt/tool-schema files.
- **`review`:** Approve or reject a proposed change set (required before `av improver apply`).
- **`rollback`:** One-command rollback to the last known-good improver version.
- **`show`:** Show one improver version's manifest content.
- **`use`:** Set the locally active improver version pointer (does not validate against the registry — use `av improver show ID`...

#### `av incident`

```text
av incident [OPTIONS] {rollback}
```

`av incident rollback` — freeze, then roll back the active improver in one command.

#### `av init`

```text
av init [OPTIONS]
```

Initialize a new Aether-Vault repository in the current directory.

#### `av inspect`

```text
av inspect [OPTIONS] TARGET
```

List the arrays in TARGET (a file, or REF:path for a committed one) with shapes, dtypes, units and statistics.

#### `av lessons`

```text
av lessons [OPTIONS] COMMAND [ARGS]...
```

The distilled, versioned "what we believe now" document.

- **`search`:** Find the lessons versions whose document mentions QUERY (case-insensitive), newest first.
- **`show`:** Show the CURRENT (latest) lessons document.
- **`update`:** Publish FILE as the new current lessons version.

#### `av license`

```text
av license [OPTIONS] COMMAND [ARGS]...
```

License keys.

- **`install`:** Check KEY (or a file holding it) and redeem it.
- **`remove`:** Forget the stored license.
- **`show`:** The license stored on this computer.

#### `av lineage`

```text
av lineage [OPTIONS] COMMAND [ARGS]...
```

Causal run graphs: explicit "this change caused that metric delta" links.

- **`link`:** 
- **`show`:** 

#### `av list-meta`

```text
av list-meta [OPTIONS]
```

Display all registered tag labels and metric keys for this repository.

#### `av log`

```text
av log [OPTIONS]
```

Show local commit history, newest first.

#### `av ls-files`

```text
av ls-files [OPTIONS]
```

List tracked files, or only those in one state (same classification as `av status`).

#### `av ls-tree`

```text
av ls-tree [OPTIONS] [REV] [PATH]
```

List the files recorded in a commit's tree (branch, tag, HEAD~N or hash), optionally under PATH.

#### `av math`

```text
av math [OPTIONS] COMMAND [ARGS]...
```

Mathematics research: Lean 4 projects and symbolic equivalence.

- **`lean`:** Inventory a Lean 4 project: theorems, defs, axioms, sorry/admit counts, build status.
- **`sympy`:** Are EXPR_A and EXPR_B the same expression? True/false/unknown, with the method that decided it.

#### `av merge`

```text
av merge [OPTIONS] [TARGET]
```

Merge another branch or commit into the current branch. Tree-level three-way merge against the nearest common ancestor: per file, whichever side changed wins; if BOTH sides changed the same file differently, the merge aborts cleanly and lists the conflicts for --ours/--theirs to resolve. --markers writes both versions into the text files instead, to be edited, added with `av add` and finished with --continue.

#### `av migrate`

```text
av migrate [OPTIONS] COMMAND [ARGS]...
```

Bring a project from another tool (`av migrate PATH_OR_URL`), or carry one to a new machine.

- **`cancel`:** Give up an unfinished migration and remove what it added.
- **`certificate`:** Migration Integrity Certificates: what a migration preserved, signed.
- **`cutover`:** One last sync and check, then stop reading the source.
- **`discover`:** Which tools' data is in PATH and the folders right below it.
- **`export`:** Copy everything git does not carry (ignored state, user config, Claude memory) plus a git bundle, with a sha256...
- **`from`:** Import from a named source: av migrate from mlflow ./mlruns
- **`guided`:** Recognise each LOCATION, show the plan, ask, and import it (`av migrate PATH_OR_URL ...`).
- **`history`:** Every migration of this repository; with an ID, every round of its syncs.
- **`hydrate`:** Fetch the files that were only referenced (all, or those below PATH) into the working tree.
- **`import`:** Verify every file's sha256, then place repo files, user config and Claude memory (remapped to this path).
- **`inspect`:** Branches, files, sizes and warnings of a source.
- **`org`:** Organisation-wide migration on the registry.
- **`pause`:** Ask a running migration to stop after the revision it is copying.
- **`plan`:** Make a plan from a source, show one, or check a plan file.
- **`report`:** The report of a migration.
- **`resume`:** Continue a paused or incomplete migration.
- **`rollback`:** Take a finished migration back: branches and tags return, its commits are removed.
- **`run`:** Run a plan file, or continue a migration.
- **`scan`:** Everything on this computer that could move: each tool's usual place, and FOLDERS.
- **`sources`:** Every source `av migrate` can read.
- **`status`:** Where the migrations of this repository stand.
- **`suggest`:** Write av-setup.patch: what a moved project's scripts, CI and workflow files need.
- **`sync`:** Fetch what is new in the source of a finished migration.
- **`to`:** Write this repository out again, for another tool.
- **`verify`:** Check a finished migration again (MIGRATION_ID), or the files of a new-machine transfer (--manifest).
- **`worker`:** Run the registry's migration jobs on this computer.

#### `av owner`

```text
av owner [OPTIONS] COMMAND [ARGS]...
```

The owner's tools.

- **`grant`:** Make another verified account an admin or developer.
- **`init`:** Make yourself the admin.
- **`launch-check`:** Check everything that must be true before real money changes hands.
- **`license`:** Issue, list and revoke license keys.
- **`license-keygen`:** Make a signing key.
- **`list`:** Every admin and developer.
- **`login`:** Sign in with the admin key (AV_OWNER_KEY, the key file or a prompt).
- **`price`:** Show and change every price.
- **`reset-key`:** Replace the admin key.
- **`revoke`:** Take an account's platform role away.

#### `av page`

```text
av page [OPTIONS] COMMAND [ARGS]...
```

A public page and badge for this model: lineage and metrics, no files.

- **`list`:** This workspace's public pages.
- **`publish`:** Make the current project's lineage and metrics public.
- **`withdraw`:** Take the current project's page offline.

#### `av physics`

```text
av physics [OPTIONS] COMMAND [ARGS]...
```

Physics-ML tooling: surrogate validation, conservation/PINN checks, uncertainty scoring.

- **`check`:** Check physical invariants (conservation, bounds, PDE residual) of a result file; exit 15 on a failure.
- **`uq`:** Interval coverage, mean width, ensemble CRPS and calibration points for an uncertainty estimate.
- **`validate`:** Compare a surrogate's output to reference data, field by field.

#### `av plan`

```text
av plan [OPTIONS] COMMAND [ARGS]...
```

Experiment plans: hypotheses, ablations, budget, stop rules.

- **`attach`:** 
- **`create`:** Register FILE as a new plan object.
- **`show`:** 
- **`validate`:** Structural check only — no network.

#### `av plugin`

```text
av plugin [OPTIONS] COMMAND [ARGS]...
```

Plugins: search the store, install, check and write them.

- **`disable`:** Switch a plugin off and keep its files.
- **`docs`:** Write the plugin's README.md from its manifest.
- **`doctor`:** The store, the installed plugins and what is wrong with them.
- **`enable`:** Switch a disabled plugin on again.
- **`info`:** Everything the store says about one plugin, and what is installed.
- **`install`:** Install plugins from the store, from a lock file, or from a wheel file.
- **`list`:** The installed plugins.
- **`new`:** Start a plugin of your own from the template, in a new folder NAME.
- **`remove`:** Remove a plugin and its files.
- **`rollback`:** Go back to the version installed before.
- **`search`:** Search the Plugin Store.
- **`test`:** Check the manifest of a plugin and run its conformance tests.
- **`update`:** Update installed plugins to the newest version that fits.
- **`verify`:** Check that installed files are still the ones that were installed.

#### `av policy`

```text
av policy [OPTIONS] COMMAND [ARGS]...
```

Branch protection policies evaluated client-side before merges/promotions.

- **`company`:** Rules every project must meet (Enterprise).
- **`list`:** 
- **`pack`:** Signed, hash-chained, append-only publication log for promotion-rule changes.
- **`remove`:** 
- **`set`:** Require METRIC OP baseline/threshold and/or a valid signature before writes land on BRANCH.

#### `av project`

```text
av project [OPTIONS] COMMAND [ARGS]...
```

Projects on the registry.

- **`delete`:** Move a project to the trash.

#### `av promote`

```text
av promote [OPTIONS] [CANDIDATE]
```

Evaluate INTO_BRANCH's armed policy against CANDIDATE's latest metrics, then land it.

#### `av prove`

```text
av prove [OPTIONS]
```

Build the Lean 4 proofs in formal/ and (with --regen-cases) their differential test cases.

#### `av pull`

```text
av pull [OPTIONS]
```

Fetch the current branch from the registry and fast-forward onto it.

#### `av push`

```text
av push [OPTIONS] [REMOTE]
```

Retry pushing locally committed but not-yet-synced commits (and tags) to the registry.

#### `av quant`

```text
av quant [OPTIONS] COMMAND [ARGS]...
```

Quantitative research: metrics, look-ahead audits, CV splits, overfitting control, backtests.

- **`backtest`:** Record a finished backtest as a run: metrics from its equity curve, files committed, data snapshot noted.
- **`cv`:** Purged/embargoed k-fold or walk-forward split manifest: index ranges, time bounds and a hash.
- **`dsr`:** Deflated Sharpe ratio of the best of N trials, and optionally the probability of backtest overfitting.
- **`leakage`:** Audit features against labels for look-ahead; exit 15 if a feature was observed after its decision time.
- **`metrics`:** Sharpe, Sortino, drawdown, Calmar, hit rate, turnover, information ratio and IC from a returns file.

#### `av quiet`

```text
av quiet [OPTIONS] COMMAND [ARGS]...
```

Keep background work and memory use down. `auto` (the default) does it by itself for full-screen programs, low memory and battery power.

- **`auto`:** Quiet by itself when something asks for it (the default).
- **`off`:** Never quiet.
- **`on`:** Quiet now, until `av quiet auto` or `off`, or for the time given.
- **`status`:** Whether quiet mode is active, and why.

#### `av reflog`

```text
av reflog [OPTIONS] [REF]
```

Show where HEAD (or a branch) has pointed, newest first: the way back after a reset.

#### `av registry`

```text
av registry [OPTIONS] COMMAND [ARGS]...
```

Registry-level operations: backup export/restore and commit attestation keys.

- **`attest`:** Attach an HMAC attestation tag to COMMIT_HASH (key required).
- **`export`:** Export commits+refs+runs+objects from the configured registry into OUT_DIR.
- **`export-signature`:** Export COMMIT_HASH's signature as a standalone record for external audit, verified elsewhere with `av registry verify...
- **`keygen`:** Generate an ed25519 signing keypair under .av/keys/.
- **`keys`:** Signing-key management — list, fingerprint, rotate.
- **`restore`:** Re-ingest an `av registry export` archive into the configured registry.
- **`verify`:** Verify COMMIT_HASH: an ed25519 commit signature when present, else a legacy HMAC attestation tag, else UNSIGNED (exit...

#### `av remote`

```text
av remote [OPTIONS] [COMMAND] [ARGS]...
```

Manage named registries (origin is the repo's own).

- **`add`:** Add a remote NAME at URL.
- **`list`:** List remotes (origin first).
- **`remove`:** Remove remote NAME (origin cannot be removed).
- **`rename`:** Rename remote OLD to NEW.
- **`set-url`:** Point remote NAME at URL (origin updates the repo's own remote_url).
- **`show`:** Show remote NAME and whether its registry answers.

#### `av replay`

```text
av replay [OPTIONS] [TARGET]
```

Print (or execute) the reproduction recipe for TARGET (a run id, commit hash, or snapshot id) — or the latest local snapshot when omitted. Also reachable as the top-level `av replay <target>` alias; TARGET resolution loads the snapshot from the local CAS or the registry, so any clone can reproduce it without the authoring machine.

#### `av replay-actions`

```text
av replay-actions [OPTIONS] TARGET
```

Replay agent DECISIONS (todo.md G.31), not just training code — TARGET is an action-log id or a run id. Combine with `av env replay <snapshot-id> --execute` first for a full environment-plus-decisions reproduction; this command deliberately does not auto-chain that heavier step itself.

#### `av repro`

```text
av repro [OPTIONS] COMMAND [ARGS]...
```

Reproducibility: capture numerics settings, then check a run reproduces.

- **`capture`:** Record RNG state, numerics switches and env vars (full RNG capture: `from av_sdk import repro`).
- **`check`:** Re-run a run's command and compare metrics and output files against the original within tolerance.

#### `av reset`

```text
av reset [OPTIONS] REV
```

Move the current branch to REV. The old tip stays in `av reflog`, so a reset can be undone.

#### `av restore`

```text
av restore [OPTIONS] PATHS...
```

Restore only PATHS (files or directories) from a commit.

#### `av revert`

```text
av revert [OPTIONS] REV
```

Undo one commit by recording a NEW commit that inverts its changes (history is kept).

#### `av rm`

```text
av rm [OPTIONS] PATHS...
```

Stop tracking PATHS and delete them; the next commit records the deletion.

#### `av run`

```text
av run [OPTIONS] COMMAND [ARGS]...
```

Experiment runs: group commits, track lineage and metrics summaries.

- **`auto-stop-check`:** Plateau/divergence/NaN detection over RUN_ID's committed METRIC history (todo.md D.19) — a one-shot check an external...
- **`branch-policy`:** Advisory branch/merge/abandon recommendations based on a run's metrics.
- **`finish`:** Complete (or fail) the active run and clear local state.
- **`integrity-check`:** Compute metric-gaming detection signals (todo.md B.10) for RUN_ID against SUITE_ID's most recent (revealed) score,...
- **`list`:** List runs known to the registry.
- **`show`:** Show one run incl. linked commits.
- **`start`:** Start a run; every subsequent commit is filed under it (also via AV_RUN_ID).
- **`stop`:** External stop (todo.md D.19/D.20) — distinct from `run finish --fail`: this is something OUTSIDE the run deciding to...

#### `av sandbox`

```text
av sandbox [OPTIONS] COMMAND [ARGS]...
```

Pluggable sandbox executor: local/docker/kubernetes/slurm, one protocol.

- **`cancel`:** 
- **`logs`:** 
- **`queue`:** List sandbox jobs recorded on the registry — across drivers/machines (todo.md G.32's "queue" surface); a `local` job...
- **`run`:** Run COMMAND inside DRIVER's sandbox.
- **`status`:** 

#### `av scheduler`

```text
av scheduler [OPTIONS] COMMAND [ARGS]...
```

External scheduler hooks: what's running, right now.

- **`queue`:** List runs currently in flight (status == running) for a scheduler to act on.

#### `av search`

```text
av search [OPTIONS] COMMAND [ARGS]...
```

Structured cross-run/lineage queries.

- **`runs`:** e.g.

#### `av secrets`

```text
av secrets [OPTIONS] COMMAND [ARGS]...
```

Encrypt the deployment .env at rest (seal / unseal / status).

- **`seal`:** Encrypt ENV_FILE into OUT under $AV_SECRETS_KEY.
- **`status`:** Report whether secrets sit in plaintext (exit 15 when they do).
- **`unseal`:** Decrypt a sealed env file; fails closed on a wrong key or an altered file.

#### `av show`

```text
av show [OPTIONS] [REV]
```

Show a commit (branch, tag, HEAD~N or hash): header, metrics, signature, and what it changed. An annotated tag shows its tag object first.

#### `av stash`

```text
av stash [OPTIONS] [COMMAND] [ARGS]...
```

Temporarily shelve uncommitted changes: staged, modified and deleted tracked files.

- **`apply`:** Apply the most recent (or a given) stash, keeping it for reuse.
- **`drop`:** Delete a stash without applying it.
- **`list`:** List stashes, newest first.
- **`pop`:** Apply the most recent (or a given) stash, then delete it.
- **`push`:** Shelve uncommitted changes (same as bare `av stash`).

#### `av stats`

```text
av stats [OPTIONS]
```

Numbers measured from this repository.

#### `av status`

```text
av status [OPTIONS]
```

Show the working tree status.

#### `av storage`

```text
av storage [OPTIONS] COMMAND [ARGS]...
```

Your own bucket for this workspace's files (Enterprise).

- **`cold`:** Move files no branch tip or tag needs to the bucket's cold class.
- **`connect`:** Connect a bucket.
- **`disconnect`:** Send new uploads to the registry's disk again; files in the bucket stay readable.
- **`migrate`:** Move files, a batch at a time.
- **`status`:** Where the files are.
- **`test`:** Check the connected bucket again.

#### `av strategy`

```text
av strategy [OPTIONS] COMMAND [ARGS]...
```

Searchable cross-lineage record: technique, hyperparameters, data mix, outcome.

- **`add`:** 
- **`search`:** 
- **`show`:** No dedicated GET-by-id endpoint — searches with no filter and picks the match, since the table is small enough that a...

#### `av support`

```text
av support [OPTIONS] COMMAND [ARGS]...
```

Support tickets (paid plans).

- **`grant`:** Let support read this workspace's content for HOURS.
- **`revoke`:** End that permission at once.
- **`status`:** Whether support may read your content right now.
- **`ticket`:** Ask for help and read the answers.

#### `av support-bundle`

```text
av support-bundle [OPTIONS] [OUTPUT_DIR]
```

Collect a redacted diagnostics bundle (versions, health/ready, repo config, migration state, container status) for a support engineer. Never includes a raw token/password/secret value — see this module's own docstring.

#### `av sweep`

```text
av sweep [OPTIONS] COMMAND [ARGS]...
```

Hyper-parameter sweeps: grid or seeded random search over child runs.

- **`best`:** The best completed trial by a metric.
- **`create`:** Expand a spec into trials and save the sweep.
- **`list`:** List this repo's sweeps.
- **`run`:** Run the pending trials as child runs; resumable after an interruption.
- **`show`:** One sweep with every trial's parameters and metrics.

#### `av switch`

```text
av switch [OPTIONS] [NAME]
```

Switch to the branch NAME, or create one with -c.

#### `av tag`

```text
av tag [OPTIONS] COMMAND [ARGS]...
```

Create, list, show and delete tags.

- **`create`:** Tag REV (default HEAD) as NAME.
- **`delete`:** Delete tag NAME here and, when the registry is reachable, there.
- **`list`:** List tags, optionally only those matching PATTERN (a glob).
- **`show`:** Show tag NAME: annotation, signature status and the commit it names.

#### `av task`

```text
av task [OPTIONS] COMMAND [ARGS]...
```

Propose and track curriculum tasks / difficulty ramps / held-out probes.

- **`accept`:** 
- **`list`:** 
- **`propose`:** 
- **`reject`:** 

#### `av test`

```text
av test [OPTIONS] [PATHS]...
```

(Development only) Run Aether-Vault's own pytest suite from source, and optionally the webui/ Vitest suite too.

#### `av tools`

```text
av tools [OPTIONS] COMMAND [ARGS]...
```

Per-improver-version tool permission manifests.

- **`manifest`:** writable paths, network policy, GPU access — enforced by `av sandbox run --improver`.

#### `av trash`

```text
av trash [OPTIONS] COMMAND [ARGS]...
```

Deleted projects and branches.

- **`empty`:** Purge everything in the trash now.
- **`list`:** What can still be restored.
- **`restore`:** Bring a deleted project or branch back.

#### `av trial`

```text
av trial [OPTIONS] COMMAND [ARGS]...
```

The free Team trial.

- **`start`:** Start the trial for the account's workspace.
- **`status`:** Days left and whether the workspace can still write.

#### `av units`

```text
av units [OPTIONS] COMMAND [ARGS]...
```

Unit conversion and dimensional checks for metrics.

- **`check`:** Check that each expected metric exists, has a unit, and that unit has the expected dimension.
- **`convert`:** Convert VALUE from unit SRC to unit DST (e.g.

#### `av unstage`

```text
av unstage [OPTIONS] [PATHS]...
```

Unstage files staged by `av add`, without touching the working tree.

#### `av update`

```text
av update [OPTIONS]
```

Check for, and optionally install, the latest aether-vault release.

#### `av upgrade`

```text
av upgrade [OPTIONS] COMMAND [ARGS]...
```

Check or apply the step from AV Lite to AV Main. History, branches, tags and project identity stay as they are.

- **`apply`:** Install AV Main if needed and record the repository format.
- **`check`:** Report the edition, the repository format and which of its data needs AV Main.

#### `av verify`

```text
av verify [OPTIONS] COMMIT_HASH
```

Verify COMMIT_HASH: an ed25519 commit signature when present, else a legacy HMAC attestation tag, else UNSIGNED (exit 0 -- unsigned commits are valid). Tamper evidence, not PKI/identity binding — proves the payload wasn't modified, not who signed it. See SECURITY.md.

#### `av watch`

```text
av watch [OPTIONS]
```

Watch for new/changed checkpoints and commit them automatically.

#### `av webui`

```text
av webui [OPTIONS]
```

Start the Aether-Vault Web UI dashboard and open it in the browser.

### Enterprise and collaboration

#### `av add-user`

```text
av add-user [OPTIONS] NAME [TOKEN]
```

Grant NAME its own access token (generating one if TOKEN is omitted). Per-user tokens work alongside the owner's shared secret; the token prints once.

#### `av admin`

```text
av admin [OPTIONS] COMMAND [ARGS]...
```

Operator-facing registry administration — not repo-scoped, run against infrastructure directly (see docs/operations/dr.md).

- **`backup`:** Create, verify, and restore full-registry backups (Postgres + CAS objects).

#### `av audit`

```text
av audit [OPTIONS] COMMAND [ARGS]...
```

Registry audit trail: who did what, when, with what outcome.

- **`anchor`:** Append the audit chain's current head to ANCHORS_PATH (an append-only file kept OFF the database host).
- **`export`:** Export the FILTERED audit trail (no pagination) as jsonl or csv, for compliance.
- **`list`:** List recent audit entries from the configured registry.
- **`prune`:** Prune old audit entries on the registry.
- **`verify`:** Verify the audit log's hash chain is intact (v1.3.3, WP-32) — reports the first broken row, if any, and whether...

#### `av auth`

```text
av auth [OPTIONS] COMMAND [ARGS]...
```

Manage the optional access-token gate ("Protected" mode). Unset/empty (the default) means "Anonymous" — no credentials needed; setting a token switches every route (reads included) to require it. The owner uses a shared secret (`set-token`); teammates get their own revocable tokens via `add-user`.

- **`add-user`:** Grant NAME its own access token (generating one if TOKEN is omitted).
- **`clear`:** Remove the access token everywhere — back to "Anonymous" mode.
- **`doctor`:** Diagnose Protected-mode onboarding: token configured, server reachable, token actually authenticates, AV_AUTH_USERS...
- **`list-users`:** List per-user access tokens (masked, never printed in full).
- **`remove-user`:** Revoke NAME's personal access token.
- **`rotate`:** Mint a fresh token, invalidating the old one immediately.
- **`set-token`:** Set (or rotate) the access token, generating one if TOKEN is omitted.
- **`status`:** Report whether an access token is currently configured, without printing it.

#### `av blackboard`

```text
av blackboard [OPTIONS] COMMAND [ARGS]...
```

Durable shared claims with authors and evidence links.

- **`list`:** 
- **`post`:** 
- **`resolve`:** 

#### `av critique`

```text
av critique [OPTIONS] COMMAND [ARGS]...
```

Structured objections attached to a change set or an improver version.

- **`add`:** 
- **`list`:** 
- **`resolve`:** 
- **`waive`:** Waiving (unlike resolving) means the objection STANDS but is deliberately overridden — requires the `review` scope,...

#### `av idp`

```text
av idp [OPTIONS] COMMAND [ARGS]...
```

Manage SSO identity providers (OIDC/SAML) on the configured registry.

- **`add`:** Register a new SSO provider.
- **`list`:** List SSO providers configured for your tenant (secrets always masked).
- **`remove`:** Delete an SSO provider.
- **`show`:** Show one SSO provider's config (secrets masked).
- **`test`:** Check that a provider's IdP metadata/config is reachable (not a full login).

#### `av list-users`

```text
av list-users [OPTIONS]
```

List per-user access tokens (masked, never printed in full).

#### `av login`

```text
av login [OPTIONS]
```

Log in via SSO and store a session for this machine (`av logout` clears it).

#### `av logout`

```text
av logout [OPTIONS]
```

Clear the locally stored SSO session (does not revoke it server-side -- use `av token revoke` for a static token, or ask an admin to revoke your session row).

#### `av remove-user`

```text
av remove-user [OPTIONS] NAME
```

Revoke NAME's personal access token.

#### `av review`

```text
av review [OPTIONS] COMMAND [ARGS]...
```

The reviewer gate: approve/reject a change set or an improver version.

- **`approve`:** 
- **`list`:** 
- **`reject`:** 

#### `av role`

```text
av role [OPTIONS] COMMAND [ARGS]...
```

List roles and manage grants (remote-administrable).

- **`bindings`:** List active role bindings on your tenant.
- **`create`:** Create a custom role from existing scopes (never more than your own token holds).
- **`grant`:** Grant ROLE_ID (see `av role list`) to SUBJECT_ID.
- **`list`:** List every role visible to your tenant — the six built-ins plus any custom ones.
- **`revoke`:** Revoke a role binding by id (see `av role bindings`).
- **`show`:** Show one role (name or id) with its scopes.

#### `av scim`

```text
av scim [OPTIONS] COMMAND [ARGS]...
```

Manage SCIM 2.0 provisioning access on the configured registry.

- **`status`:** Confirm the SCIM endpoint is mounted and reachable (needs `pysaml2`-free — SCIM has no optional dependency — but...
- **`token`:** Create/revoke tokens carrying the `scim` scope, for your IdP's provisioning connector.

#### `av tenant`

```text
av tenant [OPTIONS] COMMAND [ARGS]...
```

Manage the tenant boundary on the configured registry (remote-administrable).

- **`create`:** Provision a new tenant (requires an admin-scoped credential).
- **`entitlements`:** A tenant's plan: which paid features it may use and how many active users it may have.
- **`list`:** List every tenant on the registry (admin scope).
- **`resume`:** Lift a tenant suspension.
- **`show`:** Show your own tenant, or TENANT_REF (slug or id; needs the admin scope).
- **`suspend`:** Suspend a tenant: every one of its credentials answers tenant_denied (22) until resumed.
- **`update`:** Rename a tenant and/or replace its settings.

#### `av token`

```text
av token [OPTIONS] COMMAND [ARGS]...
```

Manage DB-backed API tokens on the configured registry (remote-administrable).

- **`create`:** Mint a new API token, scoped to your own tenant.
- **`list`:** List tokens for your own tenant (masked — the hash is never returned).
- **`revoke`:** Revoke a token by id (see `av token list`).

#### `av user`

```text
av user [OPTIONS] COMMAND [ARGS]...
```

Manage users on the configured registry's tenant (remote-administrable).

- **`create`:** Provision a local user (source='local').
- **`delete`:** Delete a user: revokes their sessions/tokens and frees the username (audit history stays).
- **`list`:** List users on your tenant.
- **`show`:** Show one user of your tenant.
- **`suspend`:** Suspend a user and immediately revoke every live session/token they hold.

#### `av webhooks`

```text
av webhooks [OPTIONS] COMMAND [ARGS]...
```

Manage signed event-webhook subscriptions on the registry.

- **`add`:** Subscribe URL to registry events, signed with SECRET.
- **`deliveries`:** v1.2.5: inspect the delivery ledger — attempts, outcomes, dead-letters.
- **`enable`:** v1.2.5: re-enable a webhook (e.g. after it auto-disabled) and clear its failure streak.
- **`list`:** List webhooks (secrets masked — never printed in full).
- **`purge`:** Delete failed or dead deliveries from the ledger (pending and delivered rows are never touched).
- **`remove`:** Delete a webhook subscription by id.
- **`replay`:** v1.2.5: re-queue one failed/dead delivery for immediate retry.
- **`show`:** v1.2.5: config + health summary + last 5 delivery outcomes for one webhook.
- **`test`:** Deliver a signed ping event to this webhook now.

#### `av whoami`

```text
av whoami [OPTIONS]
```

Show the identity the currently configured registry resolves you as.
<!-- AV:CLI_END -->

---

## Release Process

- A release is one manual step: push a version tag (`git tag v0.1.0 && git push origin v0.1.0`). `release.yml` runs on `v*.*.*` tags only.
- The version comes from the tag via `setuptools-scm`; there is no manual bump.
- Pipeline: tests (a failure blocks the release) → PyPI via Trusted Publishing (OIDC, no stored token) → engine image to GHCR and Docker Hub → SBOM and provenance attestations on the release.
- Details and one-time setup (PyPI Trusted Publisher, Packages visibility): [`VERSIONING.md`](VERSIONING.md#release-pipeline).

---

## Roadmap

- Evaluate whether the shared engine can be licensed more permissively, after the legal review (decides AV Lite's licence long-term).
- AV Driver: test add-in AMD graphics cards and macOS on real hardware, and sign the Windows filter driver.
- Shipped milestones live in the [CHANGELOG](development/CHANGELOG.md) and GitHub Releases.
- **Enterprise surface** (SSO, SCIM, RBAC, multi-tenancy, audit chain, HA, DR, metrics) is a functional demo of the architecture, not a sold or operated product. Still missing: Terraform/OpenTofu module, a drilled Kubernetes story (the Helm chart is schema-verified only), a hosted offering, and billing.

---

<p align="center">
  Built by <strong>Leon Schwarzkopf</strong>, <a href="mailto:leonschwarzkopf08@gmail.com">leonschwarzkopf08@gmail.com</a>
</p>

---

<div align="center">
  <sub>Aether Vault</sub>
</div>
