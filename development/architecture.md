# Aether-Vault Architecture

Describes the system as it exists today — what each subsystem guarantees, the exact files and functions involved, and what remains open. When this document and the code disagree, the code wins and this file owes a patch. Operational tasks live in [infrastructure.md](infrastructure.md); build history lives in [CHANGELOG.md](CHANGELOG.md).

## A0: The standard architecture

Every feature is built the same way. This chapter is binding for old code and new, and `tests/test_structure.py`,
`scripts/build_registry.py --check` and `scripts/duplication_check.py` enforce it. How to build a feature, step by step:
[docs/development/add-a-feature.md](../docs/development/add-a-feature.md).

### Four layers, imports only go down

| Layer | Package | Holds | May import |
|---|---|---|---|
| 4 Frames | `av_cli`, `av_sdk`, `av_server`, `webui`, `desktop` | Start-up, sign-in, output, the web app. No feature logic | layers 1 and 2; areas only through the generated registry |
| 3 Areas | `python/av_areas/<area>/`, `av_integrations/` | Every feature, one folder each | layers 1 and 2; another area only through its `service`, and only if named in `needs`, never in a circle |
| 2 Engine | `python/av_engine/`, `av_integrations/core/` | The vault on this computer: repository, staging, commit, restore, offline queue, registry client, safe web access | layer 1 |
| 1 Base | `python/av_core/` | Errors and exit codes, object codec, hashing, signing, `operations.py`, `area.py` | nothing from AV |

`av_plugins` sits above the SDK: it is written like a user's code, and nothing imports it. `av_driver` imports only
`av_sdk.storage`. `av_plugin_sdk` imports nothing from AV and may be used by all.

### What an area folder holds

| File | Holds | Extra allowance |
|---|---|---|
| `area.py` | The one place that declares the area. Data only | |
| `contracts.py` | Typed requests and results | |
| `rules.py` | Pure decisions: no files, no network, no clock | |
| `service.py` | What the feature does. Takes a request, returns a result, prints nothing | |
| `adapters/` | One file per outside system | `av_plugin_sdk` |
| `command.py` | Click: read options, run the operation, print | `av_cli` |
| `sdk.py` | The SDK methods | `av_sdk` |
| `server/` | Routes, tables, server work | `av_server` |
| `README.md` | Purpose, one example, what it needs | |

Its tests are in `tests/areas/<area>/`. Files an area does not need are left out; one that grows past 600 lines becomes a
folder of the same name.

### Declared once, registered everywhere

`area.py` holds one `Area(...)`: name, edition, `needs`, commands, operations, routes, SDK methods, screens and the rest.
`python scripts/build_registry.py` writes `av_areas/registry.py` from it: the command table, the help lines of `av --help`,
the lists of AV Lite and AV Main, the tenant prefixes. The registry is plain data, so `av` starts as fast as before and
imports no area it does not need. An area or folder with `ships="main"` is built into the `aether-vault` wheel only; AV
Lite knows its command names and answers `edition_required`.

### One operation, all surfaces

`av_core.operations.run(operation, request, context)` is the only way into a service. It checks the request, rights, plan
and policy, runs the service, records and audits. The command, the SDK method and the HTTP route all call it, so none of
them can skip a check. `status`, `add`, `commit` and `log` keep a direct path with the same checks, for speed. The
lifecycle graph (V1.18.0) is written here too; until it is built, a changing operation says why it names no kinds.

### Old names still import

A module that moves keeps its 1.16 name: `av_core/moved.py` lists it, and importing the old name gives the same module
object, so patches and `isinstance` checks reach the real one. `scripts/move_module.py OLD NEW` moves a module and adds the
line.

## Objective

Aether-Vault is Git-like, content-addressed version control plus a registry for machine-learning work: models, datasets, and code versioned together in one atomic commit. A commit is a single immutable snapshot of all three — the Holy Trinity — so a checkout reproduces an experiment's script, its weights, and its data pointers simultaneously, which is the reproducibility gap that bolting Git LFS or DVC onto a plain repo leaves open.

Throughput comes from a C++17 core (`src/core.cpp`, shipped as the `aether_core` extension) bound into Python via pybind11. The core hashes multi-gigabyte files in parallel across a thread pool, parses `.safetensors` into per-layer shards, and runs content-defined chunking over opaque checkpoints — work that dominates commit time and therefore belongs below the interpreter, not in it. Python owns everything users touch: the Click-based `av` CLI, the FastAPI registry server, and the framework plugins.

Storage is deduplicated by construction. Every artifact reduces to SHA-256-addressed objects in a local content-addressable store under `.av/objects/`, and every commit is a flat tree of `{rel_path: {hash, size, type, layers, chunks}}` entries referencing those objects. Identical layers across checkpoint epochs, identical chunks across fine-tune saves, and identical datasets across experiments store once — locally and on the registry alike.

The registry multiplies that property across machines: one Dockerized FastAPI service backed by PostgreSQL and RedisBloom serves any number of independent repositories, each carrying its own auto-generated `project_id`. Commits, branches, and metrics stay attributable per project even though the object store is deliberately shared and deduplicated across all of them — refs are namespaced `<project_id>/<branch>` precisely so two projects never see each other's history. A repo repoints at a different registry with `av config --remote-url`; the default remains `http://localhost:8000`.

## System Flow

One pass through the system, working tree to registry and back:

```mermaid
flowchart LR
    WT("Working tree<br/>code · weights · datasets")
    ADD("av add<br/>classify · fast-path stat · hash<br/>split or chunk · CAS store")
    IDX(".av/index<br/>staged entries · pointer paths")
    CMT("av commit<br/>deterministic sorted-JSON hash")
    DAG(".av local DAG<br/>commit JSON · branch refs<br/>pending_push queue")
    PUSH("av push<br/>batch-check then upload objects<br/>BEFORE commit rows")
    API("FastAPI registry :8000<br/>object up/down · refs · projects<br/>admin GC · optional token gate")
    PG("PostgreSQL<br/>Merkle trees · project-scoped refs<br/>metrics · extra_parents")
    RB("RedisBloom<br/>O(1) object-existence cache")
    SH("Shard volume<br/>deduplicated layer + chunk shards")
    UI("Web UI :3000<br/>dashboard · weight diff")
    CLONE("av clone / av pull<br/>fresh machine")

    WT --> ADD --> IDX --> CMT --> DAG --> PUSH --> API
    API --> PG
    API --> RB
    API --> SH
    UI -->|"fetches commits · refs · layers"| API
    CLONE -->|"resolves project · fetches history"| API
    API -.->|"history metadata + missing objects"| CLONE
```

The loop closes: a teammate on a fresh machine runs `av clone <project>`, receives the full commit graph as cheap metadata plus the default branch's materialized files, and their own commits land back in the same project because the clone inherits the source `project_id`.

Two properties of this flow deserve emphasis. First, the expensive steps — hashing, splitting, chunking — all happen client-side against local disk, so the registry stays a thin coordinator: it verifies nothing cryptographically, it stores what content-addressing already proves. Second, the flow degrades gracefully in one direction only: everything up through the local DAG works with the registry switched off, and the registry-facing steps resume exactly where they left off thanks to the pending_push queue. There is no mode where a commit succeeds locally but corrupts remotely.

Reading order for a newcomer: Objective, then System Flow, then the Staging and Commit Contracts together (they form one pipeline), then Remote Sync and Merge (they form the collaboration layer), with the remaining contracts standing more independently.

## Tech Stack

```mermaid
flowchart TB
    subgraph LOCAL["Local machine"]
        CPP["C++17 core (aether_core)<br/>parallel hashing · safetensors split · CDC"]
        BIND["pybind11 bindings"]
        CLI["Python CLI (av_cli)<br/>Click · rich · questionary"]
        PLG["Plugins (av_plugins)<br/>Lightning · Transformers · MLflow · PyTorch"]
        WEBUI["Next.js dashboard (webui)<br/>App Router · Vitest · Playwright"]
    end
    subgraph REGISTRY["Dockerized registry"]
        SRV["FastAPI server (av_server)<br/>CAS + Merkle DAG + admin GC"]
        PGS["PostgreSQL 15<br/>trees · commits · refs"]
        RBS["RedisBloom<br/>redis-stack-server"]
    end
    OPS["GitHub Actions<br/>tests.yml · release.yml · docker-edge.yml"]
    DKR["Docker Compose"]

    CLI --> BIND --> CPP
    PLG --> CLI
    CLI --> SRV
    SRV --> PGS
    SRV --> RBS
    WEBUI --> SRV
    DKR --> SRV
    DKR --> WEBUI
    DKR --> PGS
    DKR --> RBS
    OPS --> DKR
```

The stack splits at the pybind11 boundary: everything left of it is compiled, everything right of it is interpreted. `Click` owns the command surface, `rich` owns terminal presentation, and `questionary` owns interactive prompts (`av init`'s mode selection, auth prompts). The webui talks to the registry directly from the browser — the CLI never proxies dashboard traffic.

CI mirrors the runtime split as five jobs in `.github/workflows/tests.yml`: the core suite on Windows, plugin tests with framework extras on Linux, webui Vitest units, server tests against live Postgres/Redis service containers, and a full webui-e2e job running Playwright against the real compose topology. A pull request that touches CLI, C++, server, and dashboard at once exercises all five.

## Module Map

- `python/av_cli/`: the `av` command surface; what happens to a repository is done by `av_engine`:
  - `main.py` — thin compat shell: `_AuthRetryGroup` (`core.py`) construction, per-module lazy command registration (`_LAZY_LOADERS`, V1.5.0 — a command module imports only on first resolution of one of its names; `--help` order is `cli.list_commands()`'s sort, unaffected), the PEP 562 lazy `VaultClient`/`BENCHMARK_NAMES`/`_update_readme_test_badge`, and the two monkeypatch-target owners (`_find_source_root`, `_update_readme_test_badge`). `--version` reads `fsutil.get_version()` directly (not `ui.py`, which would drag in `rich`/`questionary` for a plain version string — Probleme.md #150).
  - `launcher.py` (V1.5.0) — the real console-script entry point; `os`/`sys` only at module scope, decides daemon-vs-in-process before touching `click` at all, falls back to `main.py:run`.
  - `core.py` — the command frame: root group, JSON envelope, `fail`; re-exports the engine functions older code reads from it. `_AuthRetryGroup.invoke()` wraps every command dispatch (the 401-retry flow); its client and `ui` imports stay deferred into the except handler, since it runs even for `--version`/`--help`.
  - `daemon_protocol.py`/`av_engine/daemon_common.py`/`daemon_client.py`/`daemon.py`/`cmd_daemon.py` (V1.5.0) — the background daemon (auto-spawned by default); see the Daemon Contract below.
  - command modules — every command is in an area (`python/av_areas/<area>/command/`); the `cmd_*.py` files of `av_cli` only keep the 1.16 import names working. Repository, staging, history, branches, tags, sync, diff, fsck and gc are the area `vault`.
  - feature modules — `repl.py`, `docker_runtime.py`, `update_check.py`, `speedcheck.py`, `ui.py`.
  - agent-facing command groups — `cmd_diff.py`, `cmd_run.py` (+ SDK), `cmd_env.py` (snapshot/replay incl. top-level `av replay` alias), the `evaluation` and `agents` areas, `cmd_watch.py`, the `governance` area (audit trail, registry archives, signatures), the `integrations` area (migrations, bridges, plugins, webhooks).
- `python/av_engine/`: the vault on this computer — `repo.py`, `ignore.py`, `threads.py`; `staging.py`, `objects.py`, `index.py`, `objstore.py`, `casobj.py`; `commitpath.py` (`commit_staged()` → `_finalize_commit()`, the one commit writer); `materialize.py` (`_materialize_tree()`, the one restore path), `worktree.py`, `mergeflow.py`, `merge.py`; `pending.py`, `sync.py`, `client.py`, `client_objects.py` (`VaultClient`); refs, history, handoff, sign-ins. Imports only `av_core`.
- `python/av_core/`: the base every package shares — codec, canonical bytes, signing, path and ref rules, errors and exit codes, operations.
- `python/av_server/`: the FastAPI CAS registry — `app.py` (middleware, CORS, rate limiting), `routes/` and `services/` (routes, GC, auth), `models/` (SQLAlchemy schema incl. `extra_parents`/`chunks`), `database.py` (Alembic runner), `migrations/` (versioned schema chain), `rate_limit.py` (fixed-window limiter), `redis_cache.py`, `storage.py` (`CASStorage`).
- `python/av_plugins/`: optional Lightning/Transformers/MLflow/vanilla-PyTorch callbacks that drive the engine's `commit_scoped_paths()`/`flush_pending_push()` through `_shared.py` (no chdir, no CLI hop).
- `src/`: the C++17 performance core — `core.cpp` (safetensors split + CDC chunker + parallel hashing, one shared lazily-sized `ThreadPool` since V1.5.0 — `set_max_threads()`/`AV_THREADS` — instead of one spawned per call), `sha256.cpp` (V1.5.0: bulk `update()`, no longer byte-at-a-time), `thread_pool.h`; bound as the `aether_core` pybind11 extension. Scalar-returning bindings (`hash_file`, `hash_bytes`, `hash_and_copy`, ...) release the GIL (`py::call_guard<gil_scoped_release>`); the two `py::list`-returning ones (`split_and_hash_safetensors`, `chunk_and_hash_file`) instead split into a pure-C++ `*_core()` computed under an explicit `gil_scoped_release`, with the Python container built afterward with the GIL held — releasing the GIL directly around a function that constructs Python objects is undefined behavior, not merely wrong output.
- `webui/`: Next.js App Router dashboard — sidebar tabs, Weight Diff, TokenGate, Vitest unit tests, Playwright E2E under `webui/e2e/`.
- `tests/`: roughly 330-test suite across 20 files — CLI, core bindings, server live-stack, sync, merge, plugins.
- `benchmarks/`: nine cross-tool benchmarks against Git LFS, DVC, and MLflow — one file per benchmark, plus `tool_runner.py` and `fixtures.py`.
- `scripts/`: checkout-local developer utilities, notably `scripts/check_eager_annotations.py`.
- `.github/workflows/`: CI (`tests.yml`, five test jobs), the tagged-release pipeline (`release.yml`), GHCR edge images (`docker-edge.yml`).
- `development/`: phase-by-phase [CHANGELOG.md](CHANGELOG.md), the [Probleme.md](Probleme.md) audit log, captured benchmarks, these documents.

## Staging Contract

Staging turns arbitrary working-tree files into content-addressed objects plus index entries. The whole decision chain lives in `python/av_engine/staging.py::_compute_stage_result()` — pure per-file work (hashing, split/chunk, CAS write), touching neither the shared `Index` nor stdout, which is what makes it safe to run on a worker thread. `apply_stage_result()` is the other half: the only part that mutates `Index`/prints, always run on the main thread, one result at a time. `stage_one_file()` (used verbatim by `av stash push`, so shelving never reimplements staging logic) is a thin sequential wrapper gluing the two together — the entry point every caller outside `av add` itself still uses unchanged.

`av add .` (V1.5.0) computes results for multiple files concurrently via a `ThreadPoolExecutor` sized by `--threads`/`AV_THREADS`/`.av/config`'s `"threads"` key (default: auto, sized to CPU count), then applies them serially in the exact order the (sorted) working-tree walk produced — so the resulting index is byte-identical regardless of thread count or which worker finished first. `AV_THREADS=1` (or fewer than 2 files) takes the original single-threaded code path outright, not just a pool of one, so a threading-suspected bug can be isolated by comparison. Every CAS write (`_atomic_publish_object()`) goes to a temp file in the same shard directory first, then `os.replace` — necessary now that two workers can genuinely race the same content-addressed destination (two files with identical bytes), and a real (if smaller) hardening even single-threaded, since it also closes a `Ctrl-C`-mid-copy torn-object window that predates threading entirely.

Classification happens first, via `python/av_engine/index.py::Index.classify_file()`: a fixed extension whitelist (`.py`, `.json`, `.yaml`, `.yml`, `.toml`, `.cfg`, `.md`, `.txt`) yields `code`; anything else is an `artifact`. Type only affects pointer-file behavior and lineage reporting — both types live in the same CAS.

The cheap short-circuit comes before any hashing: when the recorded size and mtime match the file's current stat, staging returns immediately. `python/av_engine/staging.py::compare_meta_safe()` backs this, and repeated `av add .` runs on an unchanged tree cost no I/O beyond stat calls. An unstage operation deliberately writes `mtime_ns=0`, which never matches a real stat, so unstaged-but-committed files correctly report as modified again.

Artifacts above the LFS threshold — default 50 MB via the `lfs_threshold_mb` config key, changed with `av config <N>` — get structure-aware storage, in priority order:

1. **Layer split** — `.safetensors` files are staged via `aether_core.stage_safetensors` (V1.6.0, default on — `AV_STAGE_FUSED=0` reverts to the legacy path below): one sequential pass parses the header, hashes each tensor layer (plus an `__header__` pseudo-layer holding the header bytes) and the whole file, and publishes each layer directly to `.av/objects`, instead of `split_and_hash_safetensors`'s fully-parallel-but-still-per-layer-re-reading hash pass plus a further Python-side per-layer read to slice+write each one. Layer boundaries come straight from the header's declared `data_offsets` (no rolling-hash decision needed, unlike CDC below) — bytes in any gap between declared layers (alignment padding some writers insert) fold into the whole-file hash only, never into a layer's own hash or its own object. A layer larger than `AV_STAGE_BUFFER_MB` (default 32 MiB) streams straight to a temp file instead of buffering the whole layer in memory, since its final content-addressed path can't be chosen until its hash is complete. The one case the fused single pass structurally cannot represent is *overlapping* declared layer ranges — a real possibility against an adversarial/corrupt header, not just a hypothetical (see `split_and_hash_safetensors_core`'s own bounds-checking comment on why the header is treated as attacker-controllable) — so it throws and the caller falls back to the legacy fully-parallel per-layer re-read, which handles overlap for free (each layer independently re-reads its own range from its own file handle). Both paths are proven byte-identical per layer (`tests/test_core.py`), not just independently "close enough."
2. **CDC chunking** — files matching the `CHUNKABLE_EXTS` set are staged via `aether_core.stage_cdc` (V1.6.0, default on — `AV_STAGE_FUSED=0` reverts to the legacy path below): one sequential pass over the file computes the whole-file hash, cuts and hashes each chunk, and publishes each chunk directly to `.av/objects`, instead of three separate read passes (`chunk_and_hash_file`'s own two, plus a further Python-side read to slice+write each chunk). `stage_cdc` shares the exact same cut-decision code (`CdcCutter`, `src/core.cpp`) as the legacy `chunk_and_hash_file` it replaces — the two are proven boundary-identical (`tests/test_core.py`), not just independently "close enough" — and any exception falls back to the legacy two-pass implementation for that file rather than failing the stage. Boundaries: gear-hash rolling cut points with min 512 KB, avg 2 MB, max 8 MB; the max is a soft cap of `max + min − 1` because a cut is only taken when at least `min_chunk` bytes remain after it — the tail never becomes a sliver. `CHUNKABLE_EXTS`: `.pt .pth .ckpt .npz .h5 .hdf5 .pb .msgpack .bin .onnx .model .arrow .feather .pkl .pickle` — uncompressed/block-structured formats where a local edit only shifts nearby chunks. Compressed/columnar containers (`.parquet`, `.zip`/`.gz`/`.tar`/`.7z`) are deliberately excluded by default — an edit there usually rewrites the whole compressed stream, so CDC boundaries wouldn't survive it — but are reachable per-glob via the `chunk` `.avattributes` flag when a repo owner has verified their export path is safe.
3. **Whole-file blob** — anything that did not split or chunk stores as one object.

Per-path overrides come from `.avattributes`, parsed by `python/av_engine/attributes.py::flags_for()` with fnmatch globs and last-match-wins semantics: `no-chunk` forces a file down the whole-file path, `chunk` force-enables CDC for a glob outside `CHUNKABLE_EXTS` (`no-chunk` wins when both are on the same matching line), `no-layer-split` keeps a safetensors or GGUF file unsplit. GGUF files are cut by `stage_gguf` into a header piece and one piece per tensor, with alignment padding belonging to the piece before it, so the pieces are exactly the file (`formal/AetherVaultFormal/GgufLayout.lean`); a header that does not describe the file leaves it whole. Both splits fall back to whole-file on any exception rather than failing the stage.

Determinism is a dedup invariant, not a nicety: the gear table in `src/core.cpp` is generated from splitmix64 with a fixed seed, so identical bytes produce identical chunk boundaries — and therefore identical chunk hashes — on every machine and every version. A nondeterministic chunker would silently break cross-version dedup and make pushed histories unreconstructable.

Threshold-crossing artifacts additionally get a pointer file written into the working tree — `<path>.av-pointer`, generated by `python/av_engine/pointer.py::create_pointer()` in a versioned `version aether-vault-pointer v1` text format carrying the hash and original size — so repositories stay browsable while payloads live in `.av/objects/`.

| Strategy | Trigger | Stored objects | Whole-file blob? |
|---|---|---|---|
| Whole-file | Code type, or artifact at/below threshold, or override flags | One object under `.av/objects/<hash[:2]>/<hash[2:]>/` | Yes |
| Layer split | `.safetensors` or `.gguf` above threshold without `no-layer-split` | Per-layer shards plus `__header__` shard | No |
| CDC chunks | `.pt`/`.pth`/`.ckpt` above threshold without `no-chunk` | Gear-hash-delimited chunks, 512 KB min / 2 MB avg / 8 MB soft max | No |

Directory staging via `av add .` skips anything matching `.avignore` (gitignore-*lite*, one plain glob per line, no negation/anchoring; scaffolded by `av file --avignore`), a real (if partial: no cross-directory `**`, root `.gitignore` only) reading of `.gitignore` when one is present, and (V1.5.0) a built-in default-ignore list of common heavy directories — `venv`, `.venv`, `node_modules`, `build`, `dist`, `.tox`, `.mypy_cache`, `.pytest_cache`, `.eggs`, `site-packages`, and friends — opt-out via `AV_NO_DEFAULT_IGNORES=1`. The old `_IGNORED_DIRS` set (`.av`/`.git`/`__pycache__`) is unconditional and unrelated to any of these three, all layered in `core.py::iter_working_files()`. Already-existing `.av-pointer` files are never re-staged as content. Every staging decision is observable: `av status` reports staged, modified, deleted, and untracked paths from the same index entries `stage_one_file()` writes. When pointers drift out of sync with their objects — interrupted runs, manual deletes — `av doctor --fix` re-links orphaned `.av-pointer` files, downloading from the registry when the object exists only there, and anything unrecoverable surfaces as a `[WARN]` rather than being fabricated.

| Situation | Behavior |
|---|---|
| Content unchanged since last stage (size + mtime match) | No-op — no hash, no copy |
| Code file | Whole-file blob, no pointer |
| Artifact below threshold | Whole-file blob, no pointer |
| Artifact above threshold, split/chunk succeeds | Shards + pointer file replaces working-tree path in the index's view |
| Split/chunk raises | Logged warning, whole-file fallback |
| Native core unavailable | Whole-file fallback for thresholded artifacts too — staging never hard-fails on a missing extension |

**Stop (V1.5.0, closed):** the no-op `av status`/`av add` gap documented in earlier BENCHMARKS.md captures was root-caused, not just described — `main.py` eagerly imported all ~45 command modules (one of them, transitively, `requests`) on every invocation regardless of which command ran, and `_IGNORED_DIRS` never included `venv`/`node_modules`, so a repo containing either got walked in full on every `add`/`status`. Fixed via lazy per-command-module loading (`main.py`'s `_LAZY_LOADERS`, see `core.py::_AuthRetryGroup`) and the default-ignore list above; current numbers in `development/BENCHMARKS.md`.

## Commit Contract

A commit records the staged snapshot into the local DAG. The tree is flat — `{rel_path: {hash, size, type, layers, chunks}}` — with no directory nesting to reconstruct; absence of a path means the file was deleted relative to the parent.

The commit hash is deterministic: SHA-256 over sorted JSON of the payload, and the payload includes `project_id`. That inclusion is deliberate collision safety — two different projects committing byte-identical trees still produce distinct hashes, so histories can never alias each other on a shared registry. Sorted keys mean the same logical commit hashes identically regardless of dict insertion order.

Parents resolve from the HEAD ref at commit time. Persistence is atomic in a specific order: the commit JSON lands in `.av/commits/` first (temp file plus replace, via `python/av_engine/fsutil.py::atomic_write_json()`), and only then does the branch ref move. A crash between the two steps leaves an orphaned commit object — recoverable, garbage — never a ref pointing at nothing.

Creation has exactly one path: `python/av_engine/commitpath.py::_finalize_commit()` handles hash computation, persist, ref advance, and remote push-or-queue for both plain `av commit` and successful `av merge`. There is no second writer, which is why merges inherit offline resilience for free. Commits optionally carry ML metadata in the same payload — `--tag` labels and `--metric key=value` pairs — so metrics ride the commit rather than a side channel.

Push ordering is a hard rule enforced inside `_finalize_commit()`: `python/av_engine/pending.py::upload_commit_objects()` first batch-checks which objects the server already has (one `POST /sync/batch-objects` round trip via `python/av_engine/client.py::VaultClient.batch_check_objects()`) and uploads only the missing ones through an 8-worker pool, and only then does `VaultClient.push_commit()` send the commit row. Order matters because server tree rows reference object hashes — a commit arriving before its objects would be a dangling snapshot.

`upload_commit_objects()` takes an optional `only_paths` set (V1.5.0) scoping its scan to just the tree entries that changed in *this* commit, instead of every tracked file — an unchanged file's object was already confirmed present server-side when it was staged. `commit_staged()` (the everyday `av commit` path) captures its own staged-paths set before `idx.clear_staged()` wipes it and passes it through; `av merge`'s call into `_finalize_commit()` deliberately passes nothing (`None` = full-tree scan), since by the time it gets there `_materialize_tree()` has already cleared every entry's staged flag on that `idx` and there is no cheap way to recover "what did this merge actually change" from it — the full scan there is a correctness floor, not an oversight. `VaultClient.server_available()` also caches its result for 1 second per `VaultClient` instance (V1.5.0) — `_finalize_commit()` calls it twice in quick succession (once via `flush_pending_push()`, once for its own push decision), and this collapses that to one real HTTP round trip without changing behavior for any other caller, none of which call it more than once per command in practice.

Unreachability never loses a commit. When the registry is unreachable, the commit stays local and enters the `.av/pending_push` queue (`python/av_engine/pending.py::queue_pending_push()`); `av push` and every subsequent commit retry it via `flush_pending_push()`.

Every ref push carries compare-and-swap (`expected_hash`, the pre-commit tip) — this is unconditional, not opt-in or scoped to "protected" branches: any ref race (two agents' commits landing concurrently) is detected server-side (409) rather than silently overwritten, and a losing race queues via the same `.av/pending_push` path as unreachability. That race also attributes the winning commit to its run (when known, via `core.py::tip_run_id()`) and carries the same `remediation` (`av pull` then `av push`) in both `error.data.ref_race` and the human-text output — matching what `av pull`'s divergence message and `av merge`'s conflict message already do.

Server-side, `push_commit()` defends itself against hostile or oversized payloads with early request-size guards in `python/av_server/server.py` — caps on tree entries (100,000), metrics (1,000), tags (200), message length (20,000), and tag length (200) — and ref names pass a strict regex (`validate_ref_name()`) because refs become filesystem paths in the storage fallback; traversal attempts like `..` components are rejected at the door.

| Commit-time outcome | Result |
|---|---|
| Registry reachable | Objects uploaded, commit row pushed, ref advanced remotely |
| Registry unreachable | Commit persisted locally, queued in `.av/pending_push`, user informed |
| 401 from a Protected registry | Identical to unreachability — queued, retried after `av auth set-token` |
| Nothing staged or nothing changed | No commit created; reports nothing to commit instead of an empty duplicate |

**Stop:** `AuthenticationError` is treated exactly like unreachability — queued and retried, never dropped. A wrong or missing token must never convert a finished local commit into a lost one; the user fixes auth with `av auth set-token` and the queue drains afterward.

**Commit journal (v1.14.0).** A commit is durable after one fsync: a record (length, sha256, JSON of commit, ref move
and queue entries) appended to `.av/journal`. The commit file, queue, ref and index are then written without fsync.
Anything else that moves a ref or rewrites the queue first calls `journal.checkpoint()`, and every command that opens a
repository replays a journal that is not fully applied; a torn last record is ignored. The persist step is
`src/commit_writer.cpp`, called by `_finalize_commit()` through `aether_core` (Python body kept for builds without it)
and by the native `av commit`, so there is still one writer.

**Native commands (v1.14.0).** `src/launcher/native_remote.cpp` runs `commit`, `push`, `clone`, `pull` and `fetch` in the launcher
for the ordinary successful case only; anything else (options it doesn't take, local changes, divergence, merges, tags
to receive, stored accounts, proxies, compression, any server or TLS error) is handed to Python with the same argv before
the repository is touched. Everything received is verified against its hash. `AV_NO_NATIVE_NET=1` forces Python.

**Credentials and transport (v1.14.0).** A token is never sent over plain `http://` to a non-loopback host unless that
remote was set with `--allow-insecure-auth` (`transport.py`; the launcher only treats literal loopback addresses as
loopback and ignores the opt-in). Native HTTPS uses WinHTTP, Network.framework or OpenSSL with certificate and host
name checks and TLS 1.2 or newer; no redirects or proxies.

## Daemon Contract (V1.5.0, default-on since V1.6.0)

`av daemon` is a background process that executes `add`/`status`/`commit`/`push`/`fetch`/`unstage`/`log`/`diff`/`context`/`run` — chosen because they run often enough for Python's own interpreter/import startup (~450-600ms even after the V1.5.0 import-graph fix) to matter, and because every module backing one of them is statically verified (AST-checked, not just trusted) to never prompt — without paying that cost per invocation. It is additive, not a second implementation: `python/av_cli/daemon.py::DaemonServer._execute()` calls `cli.main(args=argv, standalone_mode=False, ...)`, the exact same click command objects the in-process path uses, with `sys.stdout`/`stderr` redirected into buffers and `os.chdir`/an allowlisted env overlay applied for the request's duration. This is what makes a byte-identical-output test against the in-process path possible, and it means the daemon can only ever make a command faster, never behave differently.

**Entry point restructure.** `[project.scripts] av` points at `python/av_cli/launcher.py:main`, not `av_cli.main:run` — `launcher.py` imports only `os`/`sys` at module scope and decides daemon-vs-fallback before touching `click`/`core.py` at all; any fallback (including any exception on the daemon path) does `from .main import run; run()`. `av_cli.main:run` is untouched and still directly invocable, now also under the explicit alias `av-py` (`pyproject.toml`). A separate, Windows-only native launcher (`src/launcher/av_launcher.cpp`) speaks the same wire protocol directly with zero Python startup cost — see its own paragraph below.

**Allowlist gate, one shared implementation.** Which subcommand an argv is actually invoking (skipping `cli`'s own global options like `--output <value>`/`--verbose`) is computed once, in `daemon_common.first_subcommand()`, and used identically by `launcher.py`'s entry gate, `daemon_client.call_daemon()`'s pre-check, and `daemon.py`'s own server-side `handle_request()` re-check. V1.6.0 found and fixed a real bug here (Probleme.md #161): the latter two used to each have their own separate, cruder positional check, silently rejecting `av --output json status` even after `launcher.py`'s own gate had already been fixed for exactly that case.

**Transport.** Never a network-visible port. POSIX: an `AF_UNIX` socket in `$XDG_RUNTIME_DIR/aether-vault/` (falling back to `~/.aether-vault/run/`), directory mode `0700`, socket `0600`. Windows: a named pipe (`\\.\pipe\aether-vault-<user>-<key>`) created with `FILE_FLAG_FIRST_PIPE_INSTANCE` so a same-machine process can't squat the name first; the client opens it as a plain binary file (`open(path, "r+b", buffering=0)`) rather than importing `_winapi`. Framing (`daemon_protocol.py`) is a hand-rolled 4-byte big-endian length prefix plus UTF-8 JSON — chosen over `multiprocessing.connection` specifically because importing that module costs ~337ms client-side (mostly the `_multiprocessing` C extension), more than the entire startup budget the daemon exists to save.

**Naming and version skew.** The socket/pipe name itself is `sha256(protocol_version | cli_version | python_version | av_cli_source_path | realpath(repo_root))[:16]` (`daemon_common.endpoint_key()`) — a daemon started by an older `av` install is simply unreachable to a newer client by construction, no runtime check required. Two more layers catch skew that happens *after* a client has already connected: the handshake compares `cli_version` on every request, and `DaemonServer._version_drifted()` stats `av_cli/__init__.py` and the loaded `aether_core` binary's mtime/size on every request, refusing (`version_skew`) the moment either changes (the realistic `pip install -e .` mid-session case).

**Security.** A 32-byte random token (`secrets.token_hex(32)`) generated per daemon process, written to a `0600` file the client reads before connecting. The request carries the token; the response carries `HMAC(token, client_nonce)` so the client also authenticates the server — defeating a same-machine impersonator that happened to guess/leak the pipe name but not the token. `write_state_file()` writes the token file before the state file, deliberately (see Probleme.md #143): a client only discovers the daemon by first seeing the state file, so by the time that's observable the token must already be final. The env forwarded to the daemon is allowlisted (`AV_*`, `NO_COLOR`, `FORCE_COLOR`, `HOME`/`USERPROFILE`, `COLUMNS`) — never the whole environment.

**Execution model.** Exactly one request executes at a time — a real `threading.Lock` with a 250ms acquire timeout (`busy` response on contention, client falls back in-process; never worse than today). This is what lets the daemon preserve the single-commit-writer invariant around `_finalize_commit()` for free, without any daemon-specific coordination logic.

**State and staleness.** No write-back cache, ever — every command runs against the real filesystem through the same `atomic_write_*` paths as the in-process path; an external `av gc`, `av pull`, or a second `av` process (falling back in-process because the daemon was busy) writing behind the daemon's back is always seen fresh on the next request. There is deliberately no filesystem watcher in V1.5.0 — a missed event would mean `av add` silently skips a modified file, worse than the slowness a watcher would save.

**Lifecycle.** Three-state enablement (`daemon_common.enabled_mode()`), checked in this precedence order: `AV_NO_DAEMON=1` always wins (unconditional escape hatch); `AV_DAEMON` explicitly falsy (`0`/`false`/`no`) or `.av/config`'s `"daemon": {"enabled": false}` forces "use an already-running daemon but never spawn one" for this repo; `AV_DAEMON` explicitly truthy forces auto-spawn regardless of config; otherwise — **the default since V1.6.0** (V1.5.0 defaulted to "use only") — auto-spawn: a cold repo silently fires one off in the background via `daemon_client.maybe_auto_spawn()` (guarded by the same `O_CREAT|O_EXCL` lock file `av daemon start` uses, so two concurrent invocations never double-spawn), while the *current* invocation still always runs in-process rather than waiting on a cold daemon's warm-up. Idle timeout defaults to 900s (`--idle-timeout` overrides); the daemon also exits on `.av` disappearing or 3 consecutive internal errors, so a poisoned daemon cannot serve garbage indefinitely.

**Unchanged `status` / `add .` (V1.11.0).** While the daemon runs one of these two exact calls, `statcache.py` records the listing of every folder the walk visits and the size and time of every file it stats, plus the content of `.av/index`, `.av/HEAD`, `.av/config`, `.avignore` and `.gitignore`. The native launcher reprints the recorded output only when argv, folder, allowlisted environment, terminal state and all of that still match; anything else goes to the daemon. Ignore rules stay in Python. The record lives in the user's runtime folder, never in the repository, so an unpacked repository cannot decide what `status` prints. Not recorded: runs that wrote to stderr or changed the index, runs under `AV_FSMONITOR=1`, and repositories tracking a file in a skipped folder that the command never looked at.

**Idle trim (V1.6.1).** A separate, shorter threshold than the idle-timeout shutdown above: `AV_DAEMON_TRIM_SECS` (default 30) of inactivity triggers `DaemonServer.maybe_trim_idle()` on the existing 2s should-stop watchdog tick — `aether_core.release_pool()` (frees the C++ thread pool), `gc.collect()`, and (glibc Linux only; a no-op elsewhere) `ctypes`-called `malloc_trim(0)` to hand freed heap pages back to the OS. Runs at most once per idle stretch (armed again only by the next served request) and never contends with a real command — a non-blocking `_exec_lock` acquire means a trim that can't get the lock this tick just retries on the next one. `av daemon status` surfaces `rss_mb` (Linux: `/proc/self/statm`; Windows: `GetProcessMemoryInfo` via `ctypes`, `wintypes.HANDLE` argtypes required — see Probleme.md #170 for why; macOS: `resource.getrusage`), `uptime_s`, `requests_served`, and `trimmed` (whether at least one trim has happened), all refreshed after every served request and every trim — the state file is a point-in-time snapshot otherwise, previously only written once at startup. V1.6.3: the trim also clears `core._config_cache` (a stat-validated deep copy of every config the daemon ever loaded, repopulated on the next request); `av daemon status` gained `peak_rss_mb` (the kernel high-water mark, via `av_engine/sysres.py`, which now owns every RSS/RAM probe the CLI has); the state-file refresh no longer rewrites the token file unless its content differs; and every request runs with `AV_DAEMON_SERVING=1` in its env overlay, which `av add` uses to `release_pool()` right after its staging batch instead of leaving the C++ pool's idle threads around until the trim fires. rich/questionary/prompt_toolkit stay off the daemon-served paths by test, not by env var (`tests/test_import_graph.py` asserts `status`/no-op `add` never load them) — a flag nobody sets protects nothing.

**Memory envelope (V1.6.3; supersedes the V1.6.1 paragraph).** Every number lives in `development/MEMORY.md` with the before/after capture (`memory-baseline-v1.6.2.json` vs `memory-scoreboard-v1.6.3.json`, both produced by `scripts/rss_scoreboard.py` over the real CLI, measuring the whole process tree — `av` on PATH is a launcher that re-execs the real CLI, so a parent-only probe reports a 4 MB stub). Reference box: daemon idle after trim ≈ 25 MB (self-reported), ≈ 32 MB tree right after serving; `av status` ≈ 31 MB; `commit` 45 MB. The staging peak is now *derived*, not estimated: each worker holds a 1 MiB read buffer plus one layer buffer of at most `AV_STAGE_BUFFER_MB` (32; larger layers stream through a temp file) plus the header held once, so peak ≈ `workers × (AV_STAGE_BUFFER_MB + 2) + ~30 MB` — measured 161 MB at 4 workers, 97 MB with `AV_STAGE_WORKERS_MAX=2`, 33 MB with `AV_STAGE_BUFFER_MB=8` on top, all within 3 MB of the formula; a 1 GiB safetensors costs the same 63 MB as a 256 MiB one. `core.effective_stage_workers()` caps `workers` by `(available RAM − AV_STAGE_RESERVE_MB) // (AV_STAGE_BUFFER_MB + 2)` and by `AV_STAGE_WORKERS_MAX`, so the envelope never exceeds what the box can give. The earlier "≤ 384 MB at 8 workers" figure was a pre-measurement estimate with no derivation and is retired. `tests/test_memory_gate.py` (opt-in, `AV_MEMORY_GATE=1`) and the warn-only `memory-budget` CI job guard the budgets; `av doctor --resources` prints the live picture and recommends the knobs.

**Idempotent commit (V1.10.0).** A `commit` request carries an optional `intent_id` (32 hex, generated per invocation; the native launcher exports it as `AV_COMMIT_INTENT` so its Python fallback reuses it). The daemon records each executed intent's result (last 64, 15 min, also in `.av/daemon-intents.json`) and replays it on a repeat, bound to the retry's nonce, instead of committing again. The client retries `busy`/lost answers with the same id; if the daemon never answers but the branch tip moved, it exits 15 rather than re-running in-process. The field is additive: the protocol version is unchanged.

**Startup and race handling (V1.9.1).** The spawn lock now lives until the daemon is ready: `maybe_auto_spawn()` keeps it (a lock older than 15 s is treated as stale and replaced), the daemon deletes it after `write_state_file()`, and a failed spawn removes it. The daemon creates its first named-pipe instance (Windows) or probes the socket (POSIX) *before* writing state, so a losing duplicate exits quietly, and `cleanup_state_files()` only deletes files whose pid is its own, so a loser can no longer erase the winner's state. Before declaring ready the daemon runs `warm_up()` (imports `main`, every allowlisted command module and `aether_core`), and the next pipe instance is created before the current one is served, so no client sees a pipe gap. State-file refresh is throttled to once per 5 s and the version-drift stat to once per 2 s (sticky once drift is seen). `gc` joined the allowlist (Python `ALLOWED_COMMANDS` and the launcher's `kAllowedCommands` must stay equal, which `tests/test_launcher_native.py` checks). `read_status` also writes the launcher discovery file, and `av doctor` warns when the native launcher was built for another version.

**Detached spawning on Windows** tries `CREATE_BREAKAWAY_FROM_JOB` first (pip/distlib's `av.exe` console-script stub commonly wraps its own child in a Job Object with kill-on-close semantics, which a spawned daemon needs to escape), falling back to plain `DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP` on `PermissionError` (a job that itself disallows breakaway). See Probleme.md #144 for a documented, verified environment limitation this cannot code around: some sandboxed dev/CI environments tear down *any* detached child (even one launched via Windows Task Scheduler, which normally escapes any job object) on a fixed timeline — `av daemon start --foreground` under an external supervisor is the correct pattern there. (This session's native-launcher verification independently reconfirmed the same constraint: a real spawned daemon on this dev box dies within seconds regardless of what spawns it, which is why `tests/test_launcher_native.py` drives an in-thread `DaemonServer` rather than a real spawn — see that file's own docstring.)

**Native launcher (Windows, V1.6.0).** `src/launcher/av_launcher.cpp` is a separate, small (~600 line) executable that speaks the daemon's real wire protocol (`daemon_protocol.py`, protocol 1 — one request frame, one response frame, no streaming) directly: connect, send, receive, print, exit — with zero Python interpreter startup for an allowlisted command against a warm daemon. It cannot compute `endpoint_key()` itself (that folds in the Python version and this package's own resolved install path), so it uses a separate **discovery-file** handshake instead: it hashes its own resolved exe path + the repo root it found by walking up for a `.av` directory into a 16-hex-char key and looks for `<runtime_dir>/launcher-<key>.json`; on a miss (or a protocol/version mismatch) it falls back to the real Python CLI, setting `AV_LAUNCHER_EXE`/`AV_LAUNCHER_REPO` env vars to the exact two strings it hashed; `daemon_client.call_daemon()`, after any daemon round trip it completes and MAC-verifies, writes that discovery file (hashing those same two env-var strings verbatim, never re-resolving them) if those vars are set. The *next* invocation via the exe finds the file and connects directly. Falls back transparently (never a hang, never an error the user sees) for `--help`, a non-allowlisted command, no repo, `AV_NO_DAEMON`, an unreachable/stale endpoint, or a forged/rejected token — every fallback re-execs the *original, unmodified* argv via `AV_PYTHON` → `av-py.exe` next to itself → `python.exe` next to itself → a bare `python` on `PATH`, in that order. **Not wired to the `av` entry point yet** (ships as `av-native.exe`, a separate opt-in artifact — see `src/launcher/README.md` for the packaging reasoning) and **Windows-only in this revision** (no POSIX toolchain available to build or execute anything for Linux/macOS — same one-oracle-per-claim discipline as the SHA-NI backend). Building its own test suite (`tests/test_launcher_native.py`, a real compiled exe against a real in-thread daemon) found two real, previously-latent bugs — see Probleme.md #161 and the allowlist-gate paragraph above.

| Situation | Behavior |
|---|---|
| No daemon running, mode = use-only (`AV_DAEMON=0` or `.av/config` opt-out) | In-process, unchanged |
| No daemon running, mode = auto-spawn (**the default since V1.6.0**) | In-process for this call; a daemon is fired off in the background for next time |
| Daemon running, command allowlisted | Daemon serves it; output/exit code identical to in-process |
| Daemon running, command not allowlisted (`--help`, `login`, the REPL, ...) | In-process, daemon never contacted |
| Daemon busy (another request mid-flight) | In-process fallback, not a queued wait |
| Any connect/protocol/auth/version-skew failure | In-process fallback, silent unless `AV_DAEMON_DEBUG=1` |
| Native launcher (Windows): discovery file missing/stale/mismatched | Falls back to the real Python CLI, original argv unchanged |
| Native launcher (Windows): discovery file valid, daemon reachable | Direct round trip, zero Python interpreter startup |

## Remote Sync Contract

**Data-plane streaming invariants (V1.6.3).** No object is ever held whole in RAM on either side: the client uploads with an open file handle and downloads through `VaultClient.download_object` (8 MiB `iter_content`, hash verified as it lands, temp-file + rename) — `av registry export/restore` now go through the same path instead of `resp.content`/`read_bytes()`; the server streams uploads to a temp file in 4 MiB pieces (`storage.store_object`, optionally capped by `AV_MAX_UPLOAD_BYTES` — enforced against Content-Length *and* while streaming) and serves downloads with `FileResponse`. `av clone` consumes `sync.iter_project_commits()` and writes each commit file as its page arrives, keeping only the tip's tree; `av log --all` loads commit metadata without `tree` and retains only `--limit` entries while scanning (`heapq.nlargest`). Server side, GC marks reachability over streamed column tuples (`av_server/gc_mark.py`, `yield_per`), never ORM instances; audit export is a `StreamingResponse` over a server-side cursor in its own session; every list endpoint has a `limit` maximum and the formerly whole-table ones page at 500 by default (`tests/test_server_units.py` walks every GET route and fails on a new unbounded `limit`); `/api/refs` pages at 1000 (max 5000, ordered by name) — `VaultClient.list_refs` and `registry export` walk `offset` until a short page, so callers still get the complete mapping.

Sync is the team surface: clone brings a project to a fresh machine, pull moves an existing one forward, and both are built on the same primitives in `python/av_engine/sync.py`.

Clone resolves its target against `/api/projects` in three passes — exact `project_id`, exact `project_name`, then unique name prefix — implemented in `python/av_engine/sync.py::resolve_project()`. Ambiguity is an error listing the candidates; no match lists what IS available, so a typo'd clone tells you what exists.

| Resolution pass | Match condition | Failure mode |
|---|---|---|
| Exact id | `project_id` equals the argument verbatim | Falls through to name passes |
| Exact name | One `project_name` equals the argument | Multiple matches → ambiguity error |
| Unique prefix | One project name startswith the argument | Zero matches → lists every known project |

History arrives as paginated `/api/commits?include_layers=true` batches (500 per page, `fetch_project_commits()`), fully resolved trees included, which makes clones offline-self-sufficient: `av log`, `av handoff`, and metadata-level inspection all work with the registry switched off. Only the default branch's tip materializes objects initially — chosen by `pick_default_branch()` as main, then master, then alphabetically first, deterministic when a project has no conventional default — and older versions lazy-download on first checkout via `ensure_objects_local()`, which batch-checks the whole tree in one round trip and downloads only genuinely missing shards.

Cloned repositories inherit the source project's `project_id`. This is what makes collaboration converge: pushes from either copy attribute to one project on the registry, and refs stay namespaced `<project_id>/<branch>`.

Pull is deliberately fast-forward-only. The walk in `av pull` follows the remote chain from its tip, storing every new commit locally as it goes (`write_fetched_commit()`), and fast-forwarding is permitted only when the local tip is a strict ancestor of the remote tip — checked by `python/av_engine/sync.py::is_ancestor()`, which walks parent chains and follows every parent edge, so it is merge-aware. Joining the walked chain somewhere below the local tip is explicitly not enough; a repo with unpushed local commits would otherwise have them silently overwritten.

| Pull situation | Behavior |
|---|---|
| Remote tip equals local tip | Already up to date — no-op |
| Local branch has no commits yet | Fast-forward onto the remote tip |
| Local tip is a strict ancestor of remote tip | Fast-forward, after the dirty-tree guard |
| Histories diverged | Fetched commits stored locally; prints the exact resolution `av merge <remote-tip>` |
| HEAD detached | Refuses — check out a branch before pulling |
| Referenced remote commit missing | Errors naming the missing hash rather than materializing a partial history |

Divergence is not an error state — it is a handoff. The fetched commits stay on disk and the command prints the exact resolution: `av merge <remote-tip>`.

Both commands refuse to run over a dirty working tree, guarded by `python/av_engine/materialize.py::_collect_dirty_paths()`, unless `--force` is passed; `av stash` is the non-destructive alternative.

**Stop:** pull walks `parents[0]` for chain-following after normalization reconstructs the full parents array — first-parent traversal. Sufficient for fast-forward detection today but worth revisiting if criss-cross merge topologies become common.

**V1.12.0 — what the registry verifies at push.** `POST /api/commits` recomputes the commit hash from the canonical payload (`av_core.signing.canonical_commit_bytes`, `hash` and `signature` excluded) and answers 422 `commit_hash_mismatch` on a difference; `X-AV-Restore: 1` with the admin scope (registry restore) is the only bypass. Every tree entry is validated (64-hex hashes, non-negative integer sizes, path, depth, component and piece limits from `AV_MAX_*`), the body is capped by `AV_MAX_COMMIT_BODY_BYTES` (411/413), and the Merkle tree is built iteratively. A second push of an identical commit is a plain-text 409 `Commit already exists` (the client treats it as success); a different commit under a known hash is a JSON 409 `commit_conflict` (the client treats it as failure and keeps the work queued). CAS object ids are the sha256 of the exact stored bytes, signature included; the signature itself verifies over the signature-less bytes, and `read_object` returns nothing unless the bytes hash to the id.

**V1.12.0 — browser hand-off.** `POST /api/auth/handoff` (authenticated) mints a 60-second single-use code, stored hashed in Redis and consumed with `GETDEL`; `POST /api/auth/handoff/redeem {code}` returns an in-memory `avh_` access token (1 h) and sets an HttpOnly, Secure, SameSite=Strict `av_handoff` cookie scoped to `/api/auth/handoff/refresh` (7 days, rotating); `POST /api/auth/handoff/refresh` rotates it. `av webui` and the SSO callbacks open `<ui>#handoff=<code>`; a fragment never reaches a server log. A hand-off remembers a hash of the credential it was made from and stops working once that API token or session is revoked or expired; the whole refresh chain ends 7 days after its first redeem. The web UI stores no long-lived token and sends a CSP, `Referrer-Policy: no-referrer` and `nosniff`.

## Merge Contract

Merge semantics are pure algorithms with I/O kept out, living entirely in `python/av_engine/merge.py` — unit-testable in isolation by `tests/test_merge.py` and reusable by any future UI that wants merge preview.

The merge base comes from `find_merge_base()`: a two-phase walk that collects ALL of ours' ancestors into a set (stack DFS), then BFS theirs' ancestors in generation order — the first node present in ours' set is the nearest common ancestor. Every parent edge is followed, not just `parents[0]`, so it is correct on histories that already contain merges.

Tree merging is `three_way_tree_merge()` over the flat trees, per path:

| Base vs ours vs theirs | Outcome |
|---|---|
| ours == theirs | Take it (both agree, including both deleted) |
| base == ours | Theirs changed it — take theirs (add, change, or delete) |
| base == theirs | Ours changed it — keep ours |
| otherwise | Both changed differently — CONFLICT |

Entries compare by FULL dict equality, so a layer re-split that leaves content identical still reads as unchanged. Absence counts as deletion on that side. Conflicts belong to the caller: `av merge` aborts before touching anything unless `--ours` or `--theirs` resolves it. Content-level line merging is intentionally out of scope — versioned payloads are binary artifacts, and an honest abort beats a corrupt merge.

A conflict attributes both tips to their runs (when known) and always writes a structured report to `.av/last_conflict.json` (`--conflict-report PATH` for an additional copy) — same fields (`conflicts`, `ours`/`theirs`, `*_run_id`, `remediation`) in the file, the human-text output, and `error.data` under `--output json`, so no surface has to re-derive what another already computed.

A successful non-fast-forward merge creates a real two-parent commit through the same `_finalize_commit()` path as ordinary commits; `--no-ff` forces that shape even when a fast-forward would do. The wire format is asymmetric by schema evolution, not by design taste: the server stores `parents[0]` in `parent_hash` and the remainder in `extra_parents` as JSON (`python/av_server/models.py::DBCommit.extra_parents`), and read endpoints reconstruct the full parents array via `python/av_server/services/trees.py::_full_parents()` — so clients always see a complete `parents` list.

**Resolved:** the webui commit graph used to render `parent_hash` only, making merge commits appear linear. It now draws one edge per parent from the reconstructed `parents` array (lane inheritance follows the first parent), so merges fork on screen; see `webui/src/components/CommitGraph.tsx::buildGraph`.

## Restore Contract

Every working-tree write funnels through one function: `python/av_engine/materialize.py::_materialize_tree()`. Checkout, clone, pull, and merge all call it; none of them maintain a second materialization path. It writes the target tree's files (downloading missing objects from the registry when only the remote has them), removes files present in the old tree but absent from the target one, and re-stats after materializing so the index reflects fresh mtimes — meaning `av status` reads clean right after a switch instead of reporting phantom modifications.

| Caller | Tree it hands to `_materialize_tree()` |
|---|---|
| `av checkout` | The target branch tip's or resolved commit's tree |
| `av clone` | The default branch tip's tree, into a fresh repository |
| `av pull` | The remote tip's tree, post-fast-forward |
| `av merge` | The merged tree computed by `three_way_tree_merge()` |
| `av stash pop`/`apply` | The stash record's own per-file `hash`/`layers`/`chunks` (via `materialize_file()` directly, not the whole-tree helper — see `av_areas/vault/service/stash.py`) |
| `av fetch` | Not a caller — populates `.av/objects` only, via `sync.download_selected_objects()`, deliberately never touching the working tree |

Checkout accepts branch names, full commit hashes, or unique hash prefixes (the 7-character short form `av commit` prints); an ambiguous prefix is rejected with a request for more characters rather than guessed at. The dirty-tree guard from the Remote Sync Contract applies here identically — checkout refuses to overwrite uncommitted changes unless `--force` discards them, with `av stash` as the non-destructive route.

Legacy tolerance exists on the read side only: older commits shaped `{"code": {...}, "artifacts": {...}}` are normalized into the flat form when loaded, so pre-flat-format repositories keep checking out. New writes are always flat; the legacy branch exists so old data stays readable, not to preserve two writers.

**v1.14.0.** The verified, atomic write of one file is `src/materialize.cpp`, shared by `materialize_file()` (which keeps
its Python body for missing, compressed or damaged objects) and native `clone`/`pull`. Its path rules are
`av_core/relpath.py`'s, held together by a differential test.

**V1.6.0 — no double-store for split artifacts (Probleme.md #155).** `materialize_file()` used to reassemble a layer-split or CDC-chunked entry into the working tree, then *also* `shutil.copy2` the reassembled bytes into `.av/objects/<whole-hash>` — duplicating the full artifact on disk on every single restore, the exact inverse of what splitting exists to save. That second write is gone; a split entry reassembles into the working tree and stops there. Trade-off, accepted: a repeat checkout of the same split entry now always re-reassembles from shards rather than short-circuiting off a cached whole blob. Whole-file entries still `shutil.copy2` from `.av/objects` — Python's `shutil` has no reflink API and `os.link` is ruled out (a writable working-tree file must never alias the CAS).

**V1.6.0 — batch prefetch before reassembly.** The flat-tree branch of `_materialize_tree()` now calls `sync.ensure_objects_local(repo_root, client, tree)` once, up front, before its per-file loop — one batch-check round trip covering every layer/chunk/whole-file hash the whole tree references, then parallel downloads of only what's genuinely missing (sized by `python_pool_size(resolve_threads(...))`, not a hard-coded worker count). This mostly supersedes the older per-shard mitigation below for `checkout`/`stash`/`merge` (clone/pull already called `ensure_objects_local` themselves): by the time the per-file loop runs, the shards it needs are already local in the common case, so `materialize_file()`'s own per-part `server_available()` + serial `download_object` fallback rarely fires at all — it stays in place as the last-resort path (e.g. an object the prefetch batch-check somehow missed).

`materialize_file()` calls `client.server_available()` once per missing layer/chunk shard when reassembling a split artifact — for a checkpoint with hundreds of shards this used to be hundreds of real 2s-timeout-capable HTTP round trips against the same server, on the same `VaultClient` instance, in a tight loop. V1.5.0's `server_available()` 1-second per-instance cache (see the Commit Contract) collapses that to effectively one real probe per reassembly without any change to `materialize_file()` itself — this was the direct cause of the "fetch whole checkpoint" BAD benchmark row. V1.6.0's batch prefetch above goes further: in the common case this per-shard path is never reached at all.

**V1.12.0 — validated, verified, atomic restore (Probleme #257–#260).** `_materialize_tree()` first runs `pathsafe.validate_tree_paths()` over the whole target tree; an unsafe path (`..`, absolute, drive-qualified, a Windows device name, a link in a parent) raises `UnsafePathError` (`unsafe_path`, exit 15) before the first byte is written, and the registry applies the same `av_core/relpath.py` rule at push. `materialize_file()` then streams every whole-file, layer and chunk piece through sha256 into `.av-restore-<hex>` beside the destination, refetches a corrupt piece once, and `os.replace`s into place only when every piece and the whole file matched, so a failed or killed restore leaves the previous file intact.

## Object Compression Contract (v1.13.0)

Objects of 1 MiB or more are stored compressed in the local `.av/objects/<hh>/<rest>` file; the object id stays the sha256 of the **raw** bytes, so commit hashes, `.avh`, dedup and signatures do not change. `python/av_core/codec.py` defines the `avz1` form: `AVZ\x01`, a codec byte (0 stored, 1 zstd), a stride byte (1, 2 or 4) and the raw length (8 bytes, little endian), then zstd frames of 4 MiB blocks whose bytes are first regrouped by stride (a bf16 or fp32 weight file compresses about 1.4x and 1.17x; random bytes stay raw). A reader sniffs the magic, so one path serves both forms; a raw file that merely begins with the magic is kept behind a stored header, and `av gc --decompress` never unwraps it.

`commit_staged()` → `_finalize_commit()` compresses the objects of the tree it writes (`objstore.compress_tree_objects`); every reader goes through `objstore.iter_object` / `casobj.read_object`, which also verify the id. `AV_COMPRESS=0` or `compress: off` in `.av/config` stops new compression, `av gc --compress|--decompress` converts what exists.

**Wire.** The registry stores and serves raw bytes. `GET /api/health` lists `object_encodings: ["avz1"]`; a client that sees it uploads the compressed file with `X-AV-Object-Encoding: avz1`, and the registry decodes while it verifies the id (unknown encoding 415, malformed body 400, declared raw size over the upload limit 413, plan quota enforced on the raw size). Downloads stay raw and the client compresses them after fetch. An old client or an old registry simply never uses the header.

## Garbage Collection Contract

Registry-side GC is mark-and-sweep over Merkle trees, triggered by `POST /api/admin/gc` — normally via `av gc` — and implemented in `python/av_areas/vault/server/repository.py::run_garbage_collection()`.

| Phase | What happens |
|---|---|
| Mark | Load all `DBTree` rows once; traverse from every commit's root tree in memory, collecting object, layer, AND chunk hashes as alive |
| Sweep DB | Delete unreferenced `DBObject` rows (grace-period protected) then dead tree rows, batched at 500 |
| Sweep files | Purge orphaned shard files off the event loop, comparing `st_mtime` against the grace cutoff |
| Rebuild | Recreate the RedisBloom filter from surviving hashes |

Marking loads all `DBTree` rows once and traverses in memory (`_collect_alive_in_memory()`), avoiding the N+1-per-tree-node pattern the first implementation had. Objects that database rows name (suites, plans, handoffs, environment snapshots and the like) are alive too, as are the ids their JSON documents name (`gc_roots.py`). The alive set includes each entry's `object_hash` AND every layer hash AND every chunk hash — chunk shards are objects exactly like layer shards, and missing them would reap pieces a chunked checkpoint needs to reassemble.

Sweeping respects a grace period: `GC_GRACE_SECONDS = 3600` protects objects younger than one hour even when unreferenced, closing the race where a client uploads shards first and the commit row lands second — without the grace window, a GC running inside that gap deletes live in-flight objects. Deletes batch at `_GC_DELETE_BATCH = 500` rows to stay well under asyncpg's bind-parameter ceiling. Physical shard files sweep off the event loop, and the bloom filter rebuilds from surviving hashes at the end.

GC is manual by design — there is no background sweeper. Operators trigger it via `av gc` after large deletions or abandoned pushes; operational cadence guidance lives in [infrastructure.md](infrastructure.md).

**Verified:** the grace-period epoch math pins `tzinfo=utc` before calling `.timestamp()` — naive-datetime timestamps interpret host-local time and either never sweep or sweep early depending on the host's UTC offset. The comment block in `run_garbage_collection()` preserves that failure history deliberately.

## Auth Token Contract

Protected mode is optional and off by default: unset `AV_API_TOKEN` AND `AV_AUTH_USERS` means every route behaves anonymously. Both credential sources read once at process start (`python/av_server/server.py`, module level) because every `av auth ...` command writes `.env` and restarts the service — a fresh process always picks changes up, so per-request reads buy nothing.

Two credential sources, one middleware:

- `AV_API_TOKEN` — the owner's shared secret (the original single-key mode, unchanged). Resolves to the identity `owner`.
- `AV_AUTH_USERS` — JSON map `{username: token}` of per-user tokens (`av auth add-user/list-users/remove-user`). Invalid JSON fails startup loudly rather than silently looking like Anonymous mode. Each entry resolves to its username.

The single `require_token` middleware resolves Bearer tokens through both sources with `secrets.compare_digest` (owner checked first), stores the resolved username on `request.state.username`, and exempts exactly five paths:

| Exempt path | Why it stays open |
|---|---|
| `/api/health` | Docker healthchecks and the CLI's reachability probes depend on credential-free checks — gating it would make a freshly-protected server look permanently down to the very code restarting it. Liveness only: DB-free, always green, and (a pre-existing, now-fixed staleness) reports the real installed package version instead of a hardcoded string. |
| `/api/ready` | Readiness, not liveness — checks DB connectivity, Redis, and `AV_DATA_DIR` writability, returning 503 with per-check detail on failure. Same auth-exemption rationale as `/api/health` (compose healthchecks and restart logic must reach it credential-free), but it is allowed to go red when the container is genuinely unusable — that's the whole point of separating it from `/api/health`, which never does. |
| `/docs` | Swagger/ReDoc cannot attach the custom Bearer header; they expose API shape, not data |
| `/openapi.json` | Same rationale as `/docs` |
| `/redoc` | Same rationale as `/docs` |

Everything else — reads included — requires a valid credential once Protected mode is on.

**Author attribution:** `push_commit` stamps `request.state.username` as the commit author whenever the client sent the default `anonymous` author; an explicit client-set author (`AV_AUTHOR`) is never overwritten — scripts own their attribution. Anonymous mode has no identity, so authors pass through verbatim.

Client side: `python/av_engine/client.py::VaultClient` raises `AuthenticationError` on any 401; the CLI catches it centrally (the custom `_AuthRetryGroup`), prompts interactively, saves, and asks for a re-run — or queues the work when it can. Per-user tokens ride the exact same client path (`av auth set-token <personal-token>` in a teammate's repo). The webui wraps everything in `TokenGate`, which accepts a one-time `?av_token=` query parameter appended by `av webui`, saves it to localStorage, and strips it from the URL immediately on mount.

### Token scopes

An `AV_AUTH_USERS` entry may additionally carry `"scopes": [str, ...]` (`av auth add-user
NAME TOKEN --scope <s>`, repeatable). Absence — every bare-string entry, and the owner's
`AV_API_TOKEN` itself — resolves to the unrestricted wildcard `["*"]`
(`services/auth.py::_scopes_for_identity`), so a deployment with no scopes configured behaves
exactly as if every entry were unrestricted. `require_token` resolves
`request.state.scopes` alongside `request.state.username` (unconditionally, in the same
pass); a route opts into a scope check by adding `Depends(require_scope("<scope>"))`.

Enforcement is client-side for the metric/signature promotion gates (see the Promotion
Policy Contract below), which stay client-side by design. It is server-side, via scopes,
for the held-out eval vault, improver promotion, and policy-pack publication — a
client-side-only gate cannot protect an eval suite from the very agent being scored
against it. A `require_scope` denial is a `403` with `{"error": "scope_denied",
"required_scope": "<scope>"}`, distinct from `require_token`'s `401` (the caller
authenticated fine; they lack one permission), audited as `scope.denied`, and surfaced
by the CLI as exit code 20 wherever a call site maps it (see docs/agents/for-agents.md's
exit-code table).

**Verified:** stack-free unit tests (`tests/test_scopes.py`) cover scopes parsing
(additive, omitted-when-absent), `_scopes_for_identity`'s default-to-wildcard behavior,
and `require_scope()`'s allow/deny/audit logic against a stub session — no Postgres
needed. Live end-to-end 403s are proven in `tests/test_server.py` against a real route
that declares a scope requirement.

## Transport Hardening Contract

Two middleware layers harden the transport; both are env-configurable and default to safe values.

**CORS** is locked to the webui's origin by default (`AV_CORS_ORIGINS`, comma-separated; `*` reopens everything explicitly for genuinely open deployments). The historical `allow_origins=["*"]` let any page a developer visited fire requests at a reachable registry — drive-by GC/uploads.

**Rate limiting** (`python/av_server/rate_limit.py`) is a fixed-window counter keyed per client-host and bucket class, with an injectable clock so tests never sleep:

| Bucket | Default | Rationale |
|---|---|---|
| `gc` (`POST /api/admin/gc`) | `10/minute` (`AV_RATE_LIMIT_GC`) | Destructive, historically unguarded, anonymous-by-default — the one endpoint a hard cap must always protect |
| `default` (all other `/api/*`) | disabled (`AV_RATE_LIMIT_DEFAULT`) | Legitimate clients burst — 8-worker object uploads, thousand-file commits; fixed caps would false-positive. Operators opt in per deployment |

Exemptions mirror auth exactly (health + docs routes). Responses are `429` JSON with a `Retry-After` header. The check-and-increment is synchronous with no awaits inside, so it is atomic under asyncio interleaving without locks.

**Verified:** unit tests cover parse/allow/deny/rollover/per-key isolation with a fake clock (`tests/test_rate_limit.py`, no server needed); live assertions prove the GC 429 burst-block, data-plane pass-through, and CORS origin lock (`tests/test_server.py`, Docker-stack skip pattern).

## Web UI Contract

The dashboard is a Next.js App Router application under `webui/src/app`, talking straight to the registry API. The API base URL bakes in at build time via the `NEXT_PUBLIC_API_URL` argument (the compose file passes `http://localhost:8000`), so a registry behind a proxy needs a rebuild, not just a config change. Sidebar tabs: Dashboard, Commits, Branches, Metrics, Storage, Weight Diff, Projects, Runs, Improver, Regression. Project selection persists in localStorage and scopes every panel.

**Improver / Regression tabs:** `ImproverPanel` (lineage +
pending self-edits, from `GET /api/improvers`/`GET /api/change-sets`) and
`RegressionPanel` (improver churn by change-set status, the anomaly event feed via
`GET /api/events?kinds=anomaly`, and an embedded `CanaryPanel` showing pass/fail trend
from `GET /api/canary-results`) are the WebUI counterparts of `av improver`/`av canary`
and the server-side anomaly detectors (see this file's "Improver Artifact" and "Anomaly
Alerts" contract sections). `CanaryPanel` is a standalone, independently-testable
component (matching the plan's naming) embedded inside the Regression tab rather than
given its own top-level sidebar destination — one small status widget didn't warrant a
fourth new tab. All three fetch functions live in `webui/src/areas/*/data.ts` alongside every
other panel's, following the same typed-response convention.

Panel responsibilities, each backed by the same `/api` surface the CLI uses:

- **Dashboard** — stats bar, SVG commit DAG, branch/metrics/commit-log teasers at a glance.
- **Commits** — paginated, searchable log with click-to-expand rows showing the full file tree and an added/removed/changed diff vs the parent commit.
- **Branches** — full tip details, commits-ahead-of-main counts, expand-to-branch-rows, and a branch-from-here action.
- **Metrics** — per-metric show/hide chart plus a commit-by-metric table and single-branch comparison.
- **Storage** — store-wide object/size stats, file-type breakdown, largest tracked files, approximate dedup ratio from the latest snapshot.

Weight Diff is the distinctive panel: a client-side per-layer heatmap built from `include_layers` commit data (logic in `webui/src/areas/vault/diffWeights.ts`), with the `__header__` pseudo-layer filtered out since headers are metadata rather than weights. Two checkpoints drag into comparison slots; drift charts ride alongside. Because diffing happens client-side from already-fetched layer manifests, no server-side diff endpoint exists to maintain.

Auth surfaces through `TokenGate` (one-time `?av_token=` handoff, described in Auth Token Contract). Polling cadence defaults to 15 seconds via `webui/src/areas/vault/useDashboard.ts::useDashboard()` — live enough to feel current during training runs, cheap enough to leave open.

**Note:** the WEBUI commit graph draws one edge per parent (see the Merge Contract's resolved note). The Runs tab has an expandable detail view: parent-lineage chain, linked commits with messages and a metrics table, and a semantic summary composed client-side from the last two linked commits' trees (`webui/src/areas/runs/runDetail.ts` — deliberately no new server endpoint). The `av graph` OBSIDIAN export still walks `parent_hash` only, so merge diamonds render linear in generated vaults — tracked limitation, low priority because Obsidian's own graph view is the primary consumption surface there.

## Migration Contract (v1.16.0)

`av_integrations/migration` runs discover → inspect → plan → approve → transfer → verify → finalise → report. State lives in
`.av/migrations/<id>/`; commits go through `core.import_history` (the one commit writer) onto hidden refs, and finalising
moves them in one journalled step. A source is only read. Nothing is complete before it was verified, a failed or
unchecked item forbids it (`rules/`, with Lean specs), and foreign ids are metadata, never AV hashes. File formats are the
`migration-*-1.0` schemas, additive within 1.x. Exit codes 30 and 31.

## Plugin and Store Contract (v1.16.0)

A plugin is a wheel with a `plugin.json` (`plugin-1.0`). `av_plugin_sdk.Source`/`Destination` is contract version 1;
foreign source plugins speak `plugin-protocol-1.0` over JSON lines from their own process. `av plugin` installs only
what the signed index lists (ed25519, `serial`, `expires`), checks hashes and permissions, and never lets a plugin bring
AV's own package names. `av_driver` does not import `av_integrations`.

## Plugin Contract

Optional framework callbacks — Lightning, Transformers, MLflow, vanilla PyTorch — auto-stage and auto-commit checkpoints during training. Heavyweight frameworks import lazily inside their plugin modules, so installing `aether-vault` never pays for torch unless a callback actually runs.

| Module | Framework | Surface |
|---|---|---|
| `python/av_plugins/lightning.py` | PyTorch Lightning | Live `Trainer` callback + `import_checkpoint` backfill |
| `python/av_plugins/transformers.py` | HuggingFace Transformers | Live `TrainerCallback` + `import_checkpoint` backfill |
| `python/av_plugins/mlflow.py` | MLflow | `import_run` backfill (requires the `[mlflow]` extra) |
| `python/av_plugins/pytorch.py` | Vanilla PyTorch (no framework) | `AetherVaultCheckpointer` (explicit, not a hooked callback — see below) + `load_checkpoint`/`latest_checkpoint` resume + `import_checkpoint` backfill |
| `python/av_plugins/_shared.py` | all | The seam every plugin routes through: direct `core.commit_scoped_paths()`/`core.flush_pending_push()` calls, no chdir, no CLI hop |

Plugins drive add/commit through an internal seam: `_shared.py::commit_scoped()`
delegates to `core.commit_scoped_paths()` — the same function agent tooling uses — which
stages via `stage_one_file` directly (no chdir, no CLI invocation) and funnels into
`commit_staged` → `_finalize_commit`. No plugin has any chdir or in-process CLI
invocation remaining. `AV_RUN_ID` flow goes through `core.resolve_run_id()` (explicit >
`AV_RUN_ID` env > `.av/run.json` state — the one precedence rule shared with
`av commit`/`av watch`). Training-end flush is `_shared.push_pending()`, which delegates
to `core.flush_pending_push()` directly.

**Scoped commits:** every plugin add+commit pair (callbacks AND import backfills) runs through the scoping seam, which isolates one commit without destroying the change-detection baseline: staging runs against the untouched index, the scope is computed as exactly what that staging touched (new keys, changed content, staged transitions), committed through the real single code path, and everything else merges back with its staged flag untouched — an import or checkpoint commit therefore never sweeps unrelated human-staged files into its tree, and unchanged re-imports stay "Nothing to commit" no-ops. Plain `av commit` keeps full-snapshot semantics; only machine-driven plugin events are scoped.

Callbacks commit with the current step or epoch as the message, attach numeric training metrics as first-class metrics, and flush a final `av push` when training ends — so an interrupted run still leaves every intermediate checkpoint committed and queued. `dataset_paths` stages once at training start, tagged `dataset`, because there is no reliable way to auto-detect a dataset's on-disk path from a generic `Dataset`/`DataLoader` object; opt-in beats wrong-guess.

Vanilla PyTorch has no callback system to hook (unlike Lightning/Transformers), so `AetherVaultCheckpointer` is an object the training loop calls explicitly instead of a framework-injected callback — `save()` writes the `torch.save` checkpoint (model + optional optimizer/scheduler state, tagged `av_format: 1`) AND commits it in one call, `start()`/`finish()` cover the same dataset-commit and training-end-push semantics as the other plugins' hooks, and it doubles as a context manager (`with AetherVaultCheckpointer(...) as ckpt:`).

Backfill runs through matching import paths, each available as both a Python function and a CLI command: `av import-lightning`, `av import-transformers`, `av import-mlflow`, `av import-pytorch`. Imports read metrics found alongside the checkpoint (Lightning's `callback_metrics`, Transformers' `trainer_state.json` log history, MLflow's own run metrics, PyTorch's own `metrics` key), tag commits `lightning-import` / `transformers-import` / `mlflow-import` / `pytorch-import`, and re-importing unchanged content is a no-op.

## Release Contract

Versions come from setuptools-scm reading git tags — no version string is hand-maintained. Tagging `vX.Y.Z` and pushing the tag fires `.github/workflows/release.yml` (which also supports manual `workflow_dispatch` for dry runs):

1. `cibuildwheel` builds wheels for cp310–cp314 across Windows/Linux/macOS, plus an sdist job.
2. PyPI publishes via trusted publishing — OIDC, `environment: pypi`, no long-lived token.
3. A GitHub Release appears with auto-generated notes and every wheel/sdist attached; curated long-form notes link back to [CHANGELOG.md](CHANGELOG.md).
4. GHCR receives ONE consolidated **engine image** (`ghcr.io/leon1706-lol/aether-vault-engine`) tagged `:latest` + the version tag, and nothing else (the slim `server`/`webui` targets were removed in v1.10.0). The image is multi-stage (py-builder → Node 24 web-builder → runtime with BOTH Python and Node) and runs ALL subservices in ONE container dispatched by `AV_ENGINE_ROLE` (`all` | `server` | `webui`, supervised by `docker/engine-entrypoint.sh`). `AV_ENGINE_ROLE` defaults to `all`; there is no role inference from the environment.

Installed users pick releases up through `av update`; with auto-update on, a detached process (at most every 6 h, its output in `auto-update.log`, so a JSON answer stays clean) upgrades `av`, then a running local engine inside its own compose project after a database dump. The desktop app reads the same switch. `av update --docker` is the separate, opt-in path for the local backend images — restarting a running container is disruptive, so it never rides along with a plain version check; it pulls only the canonical engine image. `docker-edge.yml` pushes `:edge` engine images (+ aliases) on pushes to `master` touching code paths, between tagged releases.

Semver and deprecation policy live in [`../VERSIONING.md`](../VERSIONING.md): MAJOR breaks the CLI, `.av/` format, or API surface; MINOR is additive including new optional response fields; PATCH is safe. Deprecations get at least one full MINOR grace window and never vanish inside a PATCH; database schema changes are owned by Alembic migrations applied automatically at server startup.

`docker-edge.yml` triggers on `[master]`; `:edge` tracks every code-path push. `cibuildwheel` builds cp310–cp314, matching the supported interpreter range.

## Runs Contract

A Run is the first-class grouping for one training effort. Storage: `runs` +
`run_commits` (migration `0002`). Creation is idempotent by client-generated UUID;
pushes referencing an UNKNOWN run lazily create it in `created` state — ordering between
agents never fails a push. `metrics_summary` keeps the latest value per metric, refreshed
on every linked commit. Client surface: `av run start/finish/list/show`, `AV_RUN_ID`,
SDK `repo.runs`. Commits auto-tag `run:<id>` (tags remain part of the hashed payload).
Published schema: `av_cli/schemas/run-1.0.schema.json` — see `docs/agents/contracts.md`.

**Uncapped history (migration `0005`):** `GET /api/runs/{id}/summary` bounds its
inline `commits`/`lineage` copies (`_RUN_SUMMARY_MAX_COMMITS`/`_MAX_LINEAGE_DEPTH`) —
bounded response size for the common case, never a silent drop (it reports
`total_commits` vs. what it actually returned). `GET /api/runs/{id}/metrics` (cursor on
`(run_commits.created_at, commit_hash)`, oldest-linked-first) and
`GET /api/runs/{id}/lineage` (cursor on a resume-from run id, depth-bounded per page) are
the uncapped complements for a WebUI chart or an agent that wants everything.
`runs.policy_outcome` (JSON: `{decision, rule, at}`) records the most recent
`av promote`/merge policy decision for the run's active commit —
`POST /api/runs/{id}/policy-outcome`, called by `av_areas/evaluation/service/policy.py::report_outcome()`
as best-effort telemetry right after `enforce_policy()`/`promote()` decide (never a gate
itself; a reporting failure never blocks the promotion). Surfaced on `_run_to_dict()`
(so both `GET /api/runs/{id}` and `/summary`'s `run` field carry it) and as a badge in the
WebUI's run-detail panel.

## Events & Webhooks Contract

`events` is append-only; the autoincrement id IS the resumable cursor
(`GET /api/events?since=<id>&project_id=&kinds=&run_id=&wait=<secs>`, ascending, bounded
limit). `run_id` matches events whose payload carries that run — `commit` and
`run` kind events today; a kind with no run_id in its payload never matches, same as an
unknown project/kind narrows to nothing rather than erroring. The response also carries
`gap`/`oldest_id`: `gap: true` when `since` predates this project's oldest
retained event id (swept by `AV_EVENT_RETENTION_DAYS`) — a resuming consumer can tell
"I fell behind and missed events" apart from "there's simply nothing new yet", which a
stale cursor would otherwise make silently indistinguishable. Kinds today: commit · ref · run ·
gc · webhook_test, plus the RSI additions — improver · change_set · policy ·
canary · freeze · eval · review · blackboard · sandbox · **anomaly** (see this file's
"Anomaly Alerts Contract" section). Webhooks POST the raw JSON body with
`X-AV-Event-Id/-Kind/X-AV-Signature: hex(hmac-sha256(secret, body))`; secrets live in the
registry (signing requirement) and are never returned (masked listings only). Zero active hooks ⇒
zero background work. Retention: `AV_EVENT_RETENTION_DAYS` (default 30) swept during GC,
plus manual `DELETE /api/events?before_days=N`. Published schemas:
`av_cli/schemas/event-1.0.schema.json` (one row of `data.events`) and
`av_cli/schemas/webhook-payload-1.0.schema.json` (the signed delivery body) — see
`docs/agents/contracts.md`.

**Webhook delivery ledger (migration `0003`):** every fan-out attempt persists a
`webhook_deliveries` row BEFORE its POST (`pending`) and updates it after
(`delivered`/`failed`); failed rows carry `next_retry_at` and are re-driven by the server's
startup+interval retry worker until `AV_WEBHOOK_MAX_ATTEMPTS` (default 5) exhausts into
`dead`. Rows snapshot the event's kind/payload/project so retries reconstruct the
byte-identical signed body even after the source event is retention-swept; rows ride the
mutation's own transaction so rolled-back mutations leave no phantom records.
Observability: `GET /api/admin/webhook-deliveries?status&webhook_id&limit&offset`.

**Delivery guarantees (proven under a real multi-endpoint backlog by
`tests/test_server.py::test_webhook_backlog_delivers_all_in_order_without_starving_healthy_hook`):**
at-least-once per hook — a delivery is `delivered`, retried on schedule, or eventually
`dead`-lettered, never silently dropped. Delivery order per hook matches event creation
order (ledger ids are monotonic). One endpoint stuck failing (`poison`) dead-letters on
its own exponential-backoff schedule without delaying or skipping deliveries to any
other webhook subscribed to the same events — proven at backlog scale (20 concurrent
commits fan out to two hooks), not just a single event. `av webhooks show/deliveries`
and `POST /api/admin/webhook-deliveries/{id}/replay` reflect the ledger's real state at
any point during an in-flight backlog, not only once it drains.

## Registry Export/Restore Contract

`av registry export OUT_DIR [--project]` walks the registry's public API (commits paged,
refs, runs, then every object hash referenced in any exported tree's files/layers/chunks)
into a portable archive; every object is hash-re-verified during download.
`av registry restore ARCHIVE_DIR` re-ingests in push order (objects → commits → refs);
duplicate hashes land as idempotent 409s, so restoring into an already-populated registry
is safe. Both commands show a progress bar over their item loop (suppressed under
`--output json`) and track completed items in `ARCHIVE_DIR/.state.json`, so a killed
export/restore resumes instead of re-downloading/re-uploading everything (`--resume` is
the default; `--no-resume` forces a full pass — always safe either way, since every
write is already idempotent). Both commands call `client.server_available()` first
rather than letting an unreachable server surface as an unhandled
`requests.exceptions.ConnectionError` traceback; the round trip is proven end-to-end by
`tests/test_server.py::test_registry_export_restore_round_trip` (live-registry-gated).

## Signed Commits Contract

Optional per-repo ed25519 signing ("tamper evidence, not a trust network" — see SECURITY.md).
`av registry keygen` generates `.av/keys/signing.pem` (0600) + `.pub` via the `[sign]`
extra; when a key exists, `_finalize_commit` auto-signs after hash computation: canonical
bytes = sorted-keys JSON of the payload minus `signature`, with the timestamp normalized to
one UTC rendering (naive/aware/Z spellings of the same instant MUST verify identically —
the registry echoes naive UTC). The signature blob `{algo, public_key, sig}` rides commits
verbatim, persists in `commits.signature` (migration 0003), and survives clone/pull so `av verify
<hash>` works on any copy: signature-first, legacy HMAC attest-tag fallback, honest UNSIGNED
verdict (exit 0 — unsigned commits are valid). Signing never blocks or fails a commit.

**Key management:** `av registry keys list/fingerprint/rotate` — fingerprint is
`sha256(raw pubkey)[:16 hex]` in `xxxx:xxxx:xxxx:xxxx` form (golden-fixture tested). Rotate
archives the current keypair under `.av/keys/archive/<fingerprint>/` (never deletes it —
old commits keep verifying via their embedded public key) and generates a fresh active
key. `av registry export-signature <hash> [--out FILE]` produces a standalone,
portable signature record (adds `canonical_sha256` + `fingerprint`) for
`av registry verify <hash> --signature FILE` — detached verification needs only the
commit content and the record, no local config or registry access.

## Env Snapshot Contract

A snapshot's id IS `sha256(canonical bytes)`. For `snapshot_version: 2`,
canonical bytes = compact sorted-keys JSON of ONLY `{snapshot_version, env}` — `env`
holds reproducibility-relevant identity (python, os family, curated pins, seeds, CUDA
*toolkit* version, a configurable critical-env-var set); machine-specific `observed`
context (GPU model, driver version, hostname, conda env name, interpreter path,
`captured_at`) is captured but deliberately excluded from the hash, so two equivalent
environments on DIFFERENT machines/OSes produce the SAME id (the golden cross-machine
fixtures in `tests/test_env_snapshot.py`, run across every CI matrix leg, are the
determinism proof). Top-level flat fields (`python`, `pins`, `seeds`,
`cuda_visible_devices`) are kept for backward compatibility with every existing reader.
Legacy (no `snapshot_version`) snapshots hash exactly as before (whole dict minus
`captured_at`) — ids are only comparable within one `snapshot_version`.

Snapshots upload through the NORMAL object flow at push; commits carry
`env_snapshot_id` in the hashed payload; the server persists it on commits AND back-fills
linked runs on first link (first-link wins). Readers: `av env replay [target]` /
top-level `av replay <run-id|commit-hash|snapshot-id>` resolve from local CAS or registry;
`.avh.replay.snapshot_id` carries the pointer into agent context memory. `av env replay`
flags: `--validate` resolves every pin via `pip install --dry-run` without
installing (exit 15 on any unresolvable pin); `--execute` uses
`sys.executable -m pip` (never a bare `pip` string, which could resolve to
the wrong interpreter) and accepts `--target-venv PATH` (create-if-absent) or
`--conda-env NAME`; `--dockerfile` renders a multi-stage, non-root Dockerfile and accepts
`--cuda TAG` (nvidia/cuda base) and `--out FILE`.

## Audit Trail Contract

Every mutating API call writes `audit_log(username, action, project_id, details,
status_code)` — the status code captures the HTTP outcome ("did it land?"), not just the
attempt. Read surface: `GET /api/admin/audit?action&project_id&since&until&limit&offset`
(invalid timestamps → 422), CLI `av audit list`. Retention: `AV_AUDIT_RETENTION_DAYS`
(default 90) swept during GC plus manual prune endpoint.

## Semantic Diff Contract

`python/av_engine/semdiff.py::diff_trees(old_tree, new_tree)` is pure: added/removed/changed,
per-model layer movement (count/pct/largest movers, plus a byte-weighted
`bytes_changed`/`bytes_total`/`pct_bytes` view that deliberately diverges from the
count-based `pct` when layer sizes vary, so "half the layers changed" and "half the
storage changed" stay answerable independently), chunk reuse ratio across CDC-chunked
files (+ `chunks.dedup_efficiency` = reused/(reused+new), None when no chunks — flows into
`.avh.semantic_summary`; `chunks.status` is a sibling field ALWAYS present as
`"measured"`/`"no_chunks"`, so consumers get a stable field to branch on without a
null-check on the float — `None` stays meaningful as "no signal", not "0%"; the
byte-weighted siblings are `chunks.reused_bytes`/`new_bytes`/`dedup_efficiency_bytes`),
dataset classification (extension+name heuristics), byte totals, and a one-sentence human
summary. Consumers: `av diff`, `.avh.semantic_summary`, WebUI expanded commits and the
run-detail panel (client-side re-composition in `webui/src/areas/runs/runDetail.ts`). The
dict shape is additive-only by policy. Published schema:
`av_cli/schemas/semdiff-1.0.schema.json` — see `docs/agents/contracts.md`.

**Server-side parity:** `services/runs.py::_summarize_tree_diff()` independently
re-implements the full schema above (models/chunks/datasets, not just files/totals) — it deliberately never imports `av_cli` (the server package ships and deploys
standalone), so the two implementations are proven identical on identical input by a
shared golden-fixture test
(`tests/test_server.py::test_server_side_summary_matches_client_side_semdiff_on_the_same_trees`)
rather than by sharing code. Feeds both `GET /api/runs/{id}/summary`'s
`semantic_summary` and the new `GET /api/commits/{base}/diff/{target}` (arbitrary
two-commit compare, not just a run's two most recent linked commits — feeds the WebUI's
weight-diff arbitrary-hash compare).

## `.avh` v2 — Agent Context Memory Contract

`handoff.avh` carries `$schema` + `avh_version:"2.0"`, legacy v1 keys (never removed),
and: `lineage{run_id,parent_run_ids,code_pointer{git_remote,git_sha,dirty}}`,
`semantic_summary`, `replay{pins,seeds,cuda,commands,snapshot_id}`, and
`context_memory{notes[],metrics_history_tail[]}` — notes are APPEND-ONLY in
`.av/context/memory.jsonl` (`av context note`) and survive every regeneration.
Readers must tolerate unknown sections; writers must run `validate_handoff()` in CI paths.
Published schema: `av_cli/schemas/avh-2.0.schema.json` — see `docs/agents/contracts.md`.

## Promotion Policy Contract

Policies live in `.av/policies.json`: `{branch: {metric, op∈{<,<=,>,>=},
baseline_ref|threshold, require_signature}}` — `require_signature` is
usable standalone (no `metric` required) as a pure signature gate, checked BEFORE any
metric comparison so a denial reports "unsigned", not a misleading metric mismatch.
Enforcement points: `av merge` (current branch armed → deny, exit 16, unless --force) and
`av promote CANDIDATE --into BRANCH` (authoritative eval — merge-side check intentionally
bypassed there to avoid comparing the baseline against itself). Enforcement is
client-side; server-side authz (scopes) covers the RSI surfaces instead — see Token
scopes above. Worked examples (metric gate, signature gate, combined):
`examples/policies/`, loaded by tests so they can't rot.

`av promote --dry-run` evaluates and reports `data.decision`
(`allow`/`deny`) plus the deciding rule, touching nothing — exits 0 for BOTH decisions
(a script branches on `data`, not the exit code). Every REAL (non-dry-run) decision also
reports to `POST /api/runs/{id}/policy-outcome` for the active run (best-effort,
never blocks the promotion — see the Runs Contract section above). `promote`'s own JSON
envelope for a landing (allowed, non-dry-run) promotion is emitted AFTER the merge lands,
folding in the merge result under `data.merge` — the nested `merge` invocation's own
stdout is captured, not let through directly, so one `av promote` call never prints two
top-level JSON objects.

## Improver Artifact Contract (RSI, migration 0006)

An improver version is the agent's OWN stack (code paths, prompt files, tool schemas, a
policy-pack pointer) — content-addressed exactly like an env snapshot: canonical
sorted-keys JSON → sha256 id → CAS object (`python/av_engine/casobj.py`, generalizing
`av_engine/envsnapshot.py::canonical_env_bytes`/`env_snapshot_id`) → uploaded through the normal object
flow → a lightweight server index row (`improver_versions`: `id`, `project_id`,
`manifest_object_id`, `parent_id`, no FK on `parent_id` — same shallow/out-of-order-write
rationale as `commits.parent_hash`/`runs.parent_run_id`). `GET /api/improvers/{id}/lineage`
is the parent-chain walk, byte-for-byte the same depth/cursor/cycle-guard shape as
`GET /api/runs/{id}/lineage`. Client surface: `av improver register/init/list/show/
lineage/current/use`; local state is `.av/improver/current` (the active pointer, a plain
text file — same idiom as `.av/HEAD`) and `.av/improver/last_good` (written by `apply`,
read by `rollback`).

**Self-edit proposals (`change_sets`):** `av improver propose --diff FILE
--rationale TEXT --risk low|medium|high` is a CAS object (diff + rationale + risk) indexed
server-side with an explicit state machine — `proposed → approved|rejected`,
`approved → applied|rejected`, `applied → rolled_back` — enforced by
`POST /api/change-sets/{id}/status` (`_CHANGE_SET_TRANSITIONS`, `server.py`); an illegal
jump (e.g. straight to `applied`) is a 422, not a silent overwrite, so `av improver apply`
can never apply something nobody approved (`av improver review ID --approve|--reject`).
`av improver apply ID` mints the NEXT improver version (parented on the change set's
`improver_id`), marks the change set `applied`, records the previous pointer as
`.av/improver/last_good`, and advances `.av/improver/current`. Scope note: this records
the version/lineage transition and its audit trail; executing a diff's content inside an
isolated sandbox is `av sandbox run` — a future step can run that first and then call
`apply` to make the result official. `av improver rollback [--to ID]`
is the one-command undo: resets `.av/improver/current`, defaulting to `last_good`.

## Dual-Gate Promotion Contract (RSI)

Aether-Vault now has TWO independent promotion gates, deliberately living in separate
files rather than one merged envelope:

| Gate | Command | Rule file | Enforcement |
|---|---|---|---|
| Model | `av promote` | `.av/policies.json` | Client-side |
| Improver | `av improver promote` | `.av/improver_policy.json` | Client-side evaluation + server-side scope on the artifacts it reads |

They were considered as one `policy_version: 2` envelope and rejected: every existing
model-gate reader (`enforce_policy()`, `promote()`, `av policy set/list/remove`) does
`load_policies(repo_root).get(branch)` directly on the top-level dict — folding improver
rules in would have been a breaking change to a shape `tests/test_v120.py` already pins,
for no functional benefit. `.av/improver_policy.json` is `{branch: {require_canaries:
bool, require_signature: bool}}`, evaluated by `av improver promote [CANDIDATE] --into
BRANCH [--dry-run] [--force]` — same `--dry-run` contract as the model gate (exits 0 for
BOTH decisions; a script branches on `data.decision`, never the exit code).
`require_canaries` checks `GET /api/canary-results` for the MOST RECENT result on the
candidate improver (`av canary run` populates it — see below); `require_signature` fetches
the candidate's manifest object and verifies it via `casobj.verify_object()`. A real
(non-dry-run) landing writes `.av/improver/promoted/<branch>` = the candidate id — the
improver-side analogue of a model branch ref, though nothing else currently reads it
(a future WebUI/CLI surface can). Denial exits 16 (`policy_denied`, shared with the model
gate — this is the SAME kind of decision, just over a different artifact).

## Signed Policy Pack Contract (RSI)

A policy pack is a PUBLISHED SNAPSHOT of some policy state (typically `.av/policies.json`
and/or `.av/improver_policy.json`, though `av policy pack publish` accepts any JSON
document) on an append-only, hash-chained log — the promotion-rule analogue of signed
commits. `av policy pack publish FILE [--sign/--no-sign]`: the document is optionally
signed with this repo's ed25519 key (`casobj.sign_object`, generalizing
`signing.sign_payload` — see `casobj.py`'s module docstring for why the generic canonical
form doesn't need commit-signing's timestamp-echo normalization), written to the CAS,
uploaded, then `POST /api/policy-packs` computes `chain_hash =
sha256(f"{prev_id or ''}:{object_id}")` server-side — each pack cryptographically commits
to its predecessor, so the SEQUENCE of promotion-rule changes is tamper-evident, not just
each pack's own signature. `prev_id` defaults to the project's current tip
(`GET /api/policy-packs/latest`). There is deliberately no PUT/DELETE route for
`policy_packs` — publishing a new pack is the only mutation, which is what "append-only"
actually means here. `av policy pack show/log/verify` read the chain and (verify) confirm
both the recomputed `chain_hash` and the embedded signature. `POST /api/policy-packs`
requires the `policy:write` scope server-side (see Token scopes, above) — this is one of
the routes the client-side/server-side authz split now genuinely differs on.

## Capability Canary Contract (RSI)

A canary suite is a small, fixed set of metric-threshold checks that must not regress —
`{"checks": [{"name", "metric", "op", "threshold"}, ...]}`, evaluated against the CURRENT
HEAD commit's metrics using `av_engine/policies.py`'s `OPERATORS` (reused,
not reimplemented). `av canary register NAME FILE` content-addresses the suite and records
`name -> object_id` in `.av/canaries.json`; `av canary run NAME [--improver ID]` evaluates
it locally and, when an improver id is known and the registry is reachable, reports the
result via `POST /api/canary-results` (`canary_results`: `project_id`, `improver_id`,
`suite_object_id`, `passed`, `details`, best-effort — a failed report never fails the
canary run itself, mirroring `_report_policy_outcome`'s telemetry-only contract). A
canary that needs to actually EXECUTE arbitrary code (a held-out benchmark script, a
full eval harness) is `av sandbox run` reporting through this exact same endpoint — the
check-evaluation path here and the sandboxed-execution path there converge on one
result shape.

## Project Freeze Contract (RSI)

Global per-project kill-switch, scoped precisely to "no promotes, no
self-edits, only read + rollback" — not a blanket gate over every CLI invocation.
The check (`av_engine/freeze.py::refuse_if_frozen`) is called explicitly from exactly the promotion/self-
edit gates: `av promote`, `av improver register/propose/apply`, `av policy pack
publish`. It is deliberately NOT wired into `_AuthRetryGroup.invoke()` as a hook over
every command — those specific gate commands already talk to the registry (promotion and
publishing are inherently online operations), so the freeze check adds no network round
trip to a path that didn't already have one, whereas `av commit`/`av add`/`av status` must
stay instant and fully offline-capable (AGENTS.md non-negotiable #3). `av improver
rollback` and `av freeze off` are exempt by construction — neither calls `freeze_guard()`,
so an incident response is never blocked by the incident it's responding to.

State is server-authoritative (`project_freeze`: `project_id`, `frozen`, `reason`,
`frozen_by`, `frozen_at`) — `GET /api/freeze/{project_id}` is unauthenticated-scope (any
reachable caller can check), `POST /api/freeze/{project_id}` requires the `admin` scope
so a compromised or rogue local client can't unfreeze by simply not calling
`freeze_guard()`. `project_frozen()` fails OPEN on an unreachable registry or missing
config — freeze is an explicit, online, opt-in gate that must never itself become a new
offline-resilience hazard; it does not (and cannot) stop a fully air-gapped client, which
is a documented, deliberate trade-off, the same kind the model policy gate's own
"client-side enforcement" already makes. `av incident rollback` composes `freeze on` +
`av improver rollback` in one command — freeze first, so nothing new can land while the
rollback itself is in flight.

## Eval Registry & Integrity Contract (RSI, migration 0007)

A task/eval suite (`eval_suites`) is content-addressed exactly like an improver version —
`av eval register NAME FILE [--blind]` writes a CAS object, uploads it, and indexes it
server-side with `frozen`/`blind` flags. **Eval immutability locks:**
`PUT /api/eval/suites/{id}` (the only route that can change `object_id`/metadata) returns
`409` unconditionally once `frozen=true` — a training run cannot modify the eval it is
scored against, enforced server-side, not by convention. `av eval freeze ID` sets that
flag; there is no unfreeze route (freezing is one-way by design).

**The held-out eval vault is the token-scope mechanism, not a separate
one:** `POST /api/eval/results` requires the `scorer` scope. Operationally this means
pointing the training agent's token at a project/token pair with no `scorer` scope and a
scorer's token at one that has it — the same `require_scope()` machinery introduced for
freeze/policy-pack routes (see Token scopes, above) is what makes the vault a vault, not a
new isolation mechanism. `av eval:write` similarly gates suite registration/freezing.

**Blind / delayed scoring:** a `blind` suite's results are created with
`revealed=False`; `GET /api/eval/results` redacts `score`/`details` to `null` (while still
reporting a result exists) for any reader whose token lacks the `scorer` scope — the
agent sees its own training metrics live, the held-out score only after
`av eval reveal RESULT_ID` (also `scorer`-scoped). `_eval_result_to_dict(r, redact=...)` is
the single function both the redacted and full renderings go through, so there is exactly
one code path to audit for a leak, not two independently-maintained ones.

**External eval adapters:** `av eval adapter add NAME --command "..."`
registers a subprocess contract (`eval_adapters.command`, a JSON argv list) so a
benchmark's pass/fail can't be silently redefined by whatever happens to be checked into
the training repo at the time — `av eval adapter run NAME [--input FILE]` pipes JSON to
the adapter's stdin and requires JSON back on stdout with exit 0; a non-zero exit is
treated as a failed scoring, not swallowed.

**Reproducible scoring runs:** `av run start --kind scoring` requires both
an env snapshot (`av env snapshot` first) and a pinned git revision
(`core.capture_code_pointer()` must find a real `git_sha`) — rejected with `validation`
(exit 15) up front rather than discovered irreproducible only when someone needs to
re-run the score. `kind ∈ {train, meta, scoring, eval}` rides
`runs.kind` (migration 0006); `scoring`/`eval` are the two kinds this contract cares about.

**Metric-gaming detection signals:** `av run integrity-check RUN_ID --suite
SUITE_ID` compares the run's `metrics_summary` (training-time metrics) against the most
recent revealed eval result for that suite+run, flags any metric whose relative gap
exceeds 20%, and reports the comparison via `POST /api/runs/{id}/integrity-signals` —
best-effort telemetry (`runs.integrity_signals`, migration 0007), never a gate, same
contract as `policy-outcome`. Two signals deliberately report as explicit
`false`/`null` rather than guessing: `eval_only_improvement` (needs a training-metric time
series this one-shot comparison doesn't have) and `data_overlap` (needs eval suites to
declare the dataset object hashes they're built from, which isn't modeled yet) — an honest
"not yet computed" beats a fabricated zero that would look like a clean bill of health.

**Curriculum tasks:** `av task propose/list/accept/reject` — a lightweight
`proposed → accepted|rejected` record (`tasks`), independent of the eval-suite machinery
above; a task is a proposal for what to build an eval suite for, not a suite itself.

## Research Control Contract (RSI, migration 0008)

**Experiment plans:** `av plan create/show/attach/validate` — a plan
(hypotheses, ablations, budget, stop rules) is a CAS object, same pattern as an improver
manifest; `validate` is a pure local structural check (no network) so an agent can sanity
a plan before ever registering it. `attach` (`POST /api/runs/{id}/plan`) is deliberately
usable both before AND after `av run start` — real planning happens both ways, and there
is no reason to force a plan to exist before a run can begin.

**Budget accounts:** `budgets` scopes to one run or a whole lineage
(`scope ∈ {"run","lineage"}`, `scope_ref` = a run id either way) with three independent
dimensions — compute seconds, storage bytes, steps — each an optional limit. `POST
/api/budgets/{id}/consume` increments usage counters via `SELECT ... FOR UPDATE` (same
serialization primitive `PUT /api/refs/{name}`'s compare-and-swap already uses) and reports
`exhausted`/`exceeded_dims` in the SAME response that recorded the spend — no separate
read-after-write that could race a second concurrent consumer of the same budget. `av
budget consume` records the spend UNCONDITIONALLY (a budget is spent, never refunded, and
the record must survive even when it turns out to be over the limit) and only then exits
**17** (`budget_exhausted`) via the normal `fail()` path — `ok:false`,
`error.code=="budget_exhausted"`, `error.data` carrying the full updated row so a caller
doesn't need a second round trip to see what was actually spent. This matches every other
non-zero exit code's `ok:false` contract; `unreachable_queued`'s exit-0-on-success shape
(queued work is a safe, complete outcome) is the one documented exception to it, not a
precedent this code follows.

**Branch exploration policy:** `av run branch-policy set/show/check` is
advisory-only by design — `.av/branch_policy.json` (`{branch_if, merge_if, abandon_if}`,
each `{metric, op, threshold}`, reusing the policy gate's comparison table) is
evaluated against a run's LIVE `metrics_summary` and returns a recommendation
(`abandon` > `merge` > `branch` > `continue`, most consequential first), but never itself
branches, merges, or stops anything — those remain separate, deliberate calls
(`av branch`, `av merge`, `av run stop`). A recommendation engine that could silently
abandon a promising run on its own would be a worse failure mode than one that sometimes
has to be told twice.

**Auto-stop conditions:** `av run auto-stop-check RUN_ID --metric NAME
[--stop]` is a one-shot check an external loop re-invokes periodically (`av watch`, a
scheduler, a cron) — not a daemon of its own. It reuses the existing uncapped per-commit
metric series (`GET /api/runs/{id}/metrics`) rather than tracking a second copy of
training history anywhere, and checks three conditions in priority order: `nan` (any
NaN value ever reported), `divergence` (the latest value is worse than the best-seen value
by more than `--divergence-factor` × the best value's own scale — scale floors at 1.0 so a
loss that legitimately bottomed out near zero doesn't make every later point look
divergent), `plateau` (no improvement over the best-seen-before-the-tail across the last
`--patience` points). `--stop` (default off — report-only) calls the same
`POST /api/runs/{id}/stop` the scheduler hooks below use.

**Scheduler hooks:** `POST /api/runs/{id}/stop` sets `status="stopped"` —
deliberately a THIRD terminal state alongside `"completed"`/`"failed"`, so a lineage query
can tell "the training genuinely failed" apart from "something outside the run (a
scheduler, an auto-stop check) decided to end it," with `stop_reason` recording why.
`GET /api/scheduler/queue` is a purpose-named `status=="running"` listing (same row shape
as `GET /api/runs`) so an external bandit/scheduler doesn't have to guess which generic
endpoint models "what's currently in flight." No new event kind: a stop rides the
existing `run` event kind's `action` field, so anything already polling
`GET /api/events?kinds=run` sees it for free.

## Multi-Agent & Strategy Memory Contract (RSI, migration 0009)

**Causal run graphs:** `av lineage link --cause-type change_set|commit
--cause REF --metric NAME [--delta X] [--verified]` records an explicit, agent-authored
(or independently verified) claim — "this change caused that metric delta" — beyond the
bare `parent_run_id` pointer lineage already had. `causal_links` is a flat, append-only
log (`av lineage show [--cause REF]` filters it); nothing computes these automatically —
links are agent-authored, with an optional independently-verified flag.

**Strategy memory:** `av strategy add TECHNIQUE --outcome
worked|failed|inconclusive [--hyperparameters JSON] [--data-mix JSON] [--run ID]...` is a
searchable record beyond `.avh`'s per-repo context-memory notes — `av strategy search
[--technique] [--outcome] [--q SUBSTRING]` queries across the whole project, not just the
current checkout. `q` does a simple case-insensitive substring match over `technique`
(`ilike`) rather than a full-text engine — the searchable store this item asks for, sized
for a table an agent skims, not one it fuzzy-searches at scale.

**Distilled lessons:** `av lessons update FILE` publishes a new CAS-object
version of the project's "what we believe now" document; `av lessons show` resolves the
latest by `created_at`, same `/latest` pattern as policy packs (migration 0006) minus the
hash-chain — lessons revise freely, they are not a tamper-evident policy log. `runs.lessons_id`
(this run's agent read this version before starting) exists in the schema for a future
`av run start --require-lessons-read` warn-don't-block check; the column is real, that CLI
enforcement is not yet wired into `av run start` itself.

**Cross-run search:** `av search runs --metric NAME --direction up|down
[--min-delta X]` — e.g. "all runs where eval_acc rose after the change that produced
them." Deterministic and structured (fixed query parameters, not a free-text/LLM query
grammar): `GET /api/search/runs` scans one project's runs (bounded at 500, newest-first)
and compares each to its PARENT run's latest value for the same metric — no external
index, no vector store, exactly the shape needed at the scale this tool targets.

**Reviewer gate + critiques:** `av review approve|reject TARGET_ID
[--target-type change_set|improver]` requires the `review` scope AND rejects a
self-review (the target's own proposer) with 422 — "another agent (or human) must
approve" is an enforced server-side fact, not a client-side convention. `reviews` and
`critiques` both use a `target_type`/`target_id` pair (not a `change_set_id` column) so
the SAME review/critique mechanism covers both an in-flight change set AND the improver
version that eventually gets promoted — `av improver promote`'s `require_review` policy
checks `GET /api/reviews?target_type=improver&target_id=<candidate>` and
`GET /api/critiques?target_type=improver&target_id=<candidate>&status=open` directly
against the CANDIDATE, regardless of which change set (if any) produced it. A denial from
`require_review` specifically exits **19** (`review_required`), not 16 — "nobody has
signed off yet" needs a different remediation than "the metrics/signature don't qualify."
`av critique resolve ID` (anyone) vs. `av critique waive ID --resolution TEXT` (the
`review` scope only) are deliberately different verbs: waiving means the objection STANDS
but is overridden, always audited (`critique.waived`), never a silent bypass.

**Shared blackboard:** `av blackboard post CLAIM [--evidence type:ref]...`
/ `list [--status]` / `resolve ID` — a durable claim store beyond the ordered event
stream, for hypotheses that outlive any single event (`evidence` is a flat
`[{"type","ref"}]` list, not a foreign-keyed join, matching this schema's shallow-write
convention throughout).

## Sandbox Execution Contract (RSI, migration 0010)

**Sandbox executor:** the `sandbox` area (`python/av_areas/sandbox/`) defines one driver
protocol (`adapters/base.py::SandboxDriver` — `submit`/`status`/`cancel`/`logs`) resolved by name
via `get_driver(name, repo_root)`. `local` (`adapters/local.py`) is deliberately
**synchronous** — it runs the real command inside `submit()` via `subprocess.run()` and
persists the terminal result to `.av/sandbox/jobs/<job_id>.json`; `docker`
(`adapters/docker.py`) is **asynchronous**, starting a detached container
(`docker run -d --name av-sandbox-<job_id>`) that `status()`/`cancel()`/`logs()`
re-query by name from a later, separate CLI invocation. A bare subprocess PID is not a
safe handle to re-attach to days later (PIDs recycle); a container name, Kubernetes pod,
or Slurm job name are real backend-tracked handles, which is why only `local` collapses
submit-and-wait into one call — see `base.py`'s module docstring for the full reasoning.
`av sandbox run/status/cancel/logs` is the CLI surface; jobs are best-effort reported to
`sandbox_jobs` (`POST/GET /api/sandbox/jobs`) after the local operation completes, never
blocking it — a reporting failure never masks or reverses a real sandbox result.

**V1.12.0 — isolation you choose and can read back.** `av sandbox run --driver` is required (the SDK's `sandbox_run(driver=...)` too) and every result carries `isolation`: `none` (local), `container` (docker) or `cluster` (kubernetes, slurm). Job ids must match `^[A-Za-z0-9][A-Za-z0-9_-]{0,62}$` (`service/ids.py`), checked in the CLI, the SDK and every driver before any path or name is built. The Docker driver runs as 65534 with all capabilities dropped, no-new-privileges, a read-only root, a `/tmp` tmpfs and pid, cpu and memory limits. The Kubernetes driver applies a per-job deny-all NetworkPolicy before the pod (`AV_K8S_NETWORK_POLICY=preprovisioned` expects an operator-provided one), runs unprivileged on an `emptyDir`, and mounts host paths only below `AV_SANDBOX_ALLOWED_ROOTS`. A non-empty `network_destinations` is refused: no driver can enforce a destination allowlist. `av replay-actions --execute` needs a non-local driver, a log signed by a trusted key (`.av/trusted_keys`, `AV_TRUSTED_KEYS`), a structured argv with no shell or inline-code wrapper, and `--yes` in json mode; a denial exits 16 `policy_denied`.

**Tool permission manifests:** a per-improver-version allowlist CAS object
(`av_areas/agents/service/manifest.py`) — `{"writable_paths": [glob,...], "network": "none"|"bridge",
"network_destinations": [...], "gpu": bool}` — stored locally at
`.av/tool_manifests/<improver_id>.json` and optionally published to `tool_manifests`
(`POST /api/tool-manifests`, `improver:write` scope). `load_manifest()` fails **closed**:
a missing manifest resolves to `DEFAULT_MANIFEST` (no writable paths, no network, no GPU),
matching this project's freeze/scope convention of denying by default rather than
allowing. `verify_spec_against_manifest(spec, manifest)` is the ONE place a `JobSpec` is
checked against its manifest — `sandbox/service/jobs.py::run()` calls it before
`driver.submit(spec)`, so a violation aborts before any driver ever runs
anything; no driver re-implements the parsing, each only enforces what it is actually
capable of (`docker`'s `--network none` is a real, binary block; `local` cannot sandbox
network access without extra OS tooling this project doesn't depend on, which
`adapters/local.py`'s own docstring says plainly rather than implying a guarantee it can't
keep). `av tools manifest show/set/verify` — `verify` is a pure dry-run that touches
nothing, letting an agent check a prospective job against a manifest before ever
submitting it.

**Deterministic action replay:** `.av/actions.jsonl`
(`python/av_engine/actionlog.py::log_action()`) is an append-only per-decision log — the same
shape `.avh`'s `.av/context/memory.jsonl` already established for free-text agent notes,
applied here to structured `{"ts","actor","action","details","command"}` entries instead.
`publish_action_log()` content-addresses the full log (the same CAS pattern every other
RSI artifact uses) and posts it to `action_logs` (`POST /api/action-logs`). `av
replay-actions <run-id|log-id>` fetches the log (by id directly, or by resolving a run's
recorded action-log id), prints the recorded action sequence, and — with `--execute` —
re-runs each entry's recorded `command` through the **local driver only** (a fixed safety
default, not configurable per-invocation) comparing exit codes against what was originally
recorded, so replay can prove a training agent's non-training DECISIONS were reproducible,
not just its training code.

**Resource controller integration:** `drivers/kubernetes.py`
(`kubectl apply -f -` / `get pod -o jsonpath` / `delete pod --now` / `logs`) and
`drivers/slurm.py` (`sbatch` a generated batch script / `squeue --name` falling back to
`sacct --name` for completed jobs / `scancel --name`) implement the identical protocol,
addressed by the same `av-sandbox-<job_id>` name Slurm and Kubernetes jobs share with
Docker's container-naming convention. Both are proven by contract tests against a faked
`subprocess.run` (`tests/test_sandbox_drivers.py`, mirroring `tests/test_docker_runtime.py`'s
established fake-subprocess pattern) — command construction and status-string parsing are
real, exercised code; no live cluster is required or assumed. `av sandbox queue` lists
`sandbox_jobs` server-side across drivers, giving an external scheduler one place to see
what's in flight regardless of which backend is running it.

**Migration 0010** adds `sandbox_jobs`, `tool_manifests`, and `action_logs` — no columns on
any existing table, since a sandbox job, manifest, or action log is always independently
addressable and never mandatory context for a run the way `runs.plan_id`/`runs.budget_id` are.

## RSI SDK Surface Contract

`av_sdk.Repo` gained one method per WRITE operation an autonomous loop actually needs to
ACT on its own self-improvement cycle: `improver_register/propose/review/apply/rollback/
promote/show/lineage/current/use`, `canary_run`, `freeze_status/set`, `eval_show/freeze/
score/reveal`, `budget_set/show/consume`, `plan_create/attach`, `review_submit`,
`critique_add/finalize`, `lessons_update/show`, `blackboard_post/resolve`, `strategy_add`,
`lineage_link`, `search_runs`, `sandbox_run/status`, `tool_manifest_set`. Each raises the
matching typed `SDKError` subclass (`ScopeDeniedError`, `BudgetExhaustedError`,
`ReviewRequiredError`, …) rather than a bare exit code, continuing the pattern
`av_sdk/exceptions.py` already established for the substrate surfaces.

**Single code path.** Every method runs the same operation as the command (`av_areas/<area>/service/`) through
`operations.run`. A refusal is an `AVError` there; the command turns it into `fail` and an exit code, the SDK into a
typed `SDKError` with the same code and message.

**Scope decision, documented rather than silently cut:** pure list/search/show-many
endpoints (`av improver list`, `av task list`, `av strategy search`, `av eval adapter
list`, etc.) are NOT mirrored on `Repo` — each is one `GET` with no decision logic, no
more discoverable through the SDK than `av ... list` itself, and thirty near-identical
passthrough methods would add class surface for negative real value. An agent that needs
one reaches it via `self._client()` directly or the CLI. `av improver policy set/list/
remove` (local-only config, never a network call) is CLI/SDK-`self._client()`-only for the
same reason.

`run_start()` captures `code_pointer` via `core.capture_code_pointer()`; `context_note()`
and `av context note` are one operation (`agents.context-note`), pinned by `tests/test_av_sdk.py`'s parity test.

## Anomaly Alerts Contract (RSI)

Four server-side detectors, each emitting a `kind="anomaly"` event (payload always
carries a `"type"` discriminator) ALONGSIDE whatever event the mutation already emits —
`services/events.py::_emit_event()`'s existing webhook fan-out is the ONLY delivery path; a
monitoring hook subscribes to `kinds=anomaly` to get a low-noise security/regression feed
without filtering the full event stream itself. No new table, no new delivery mechanism.

| Type | Trigger | Detector |
|---|---|---|
| `metric_jump` | A metric present in both a commit and its parent changed by ≥ `AV_ANOMALY_METRIC_JUMP_RATIO`x (default 3.0) | `_detect_metric_jump()`, called from `POST /api/commits` |
| `mass_rewrite` | ≥ `AV_ANOMALY_MASS_REWRITE_FILES` (default 200) files added/removed/changed vs. the parent commit's tree | Same call site, reusing `_summarize_tree_diff()` (the Run Summary endpoint's own tree-diff function — one implementation, not a second one) |
| `policy_change` | Any policy pack publish, in either direction (tightened or loosened) | `POST /api/policy-packs`, alongside its existing `kind="policy"` event |
| `auth_spike` | ≥ `AV_ANOMALY_AUTH_SPIKE_THRESHOLD` (default 5) auth failures for the same identifier within `AV_ANOMALY_AUTH_SPIKE_WINDOW_SECS` (default 60s) | `require_token`'s 401 branch (keyed by client host — no identity resolved yet) and `require_scope()`'s 403 branch (keyed by the resolved identity) |

**Detectors never fail the mutation they're inspecting** — `_detect_commit_anomalies()`
wraps its own body in a bare `except Exception` (logged, not raised): a detector bug must
never turn into a failed commit. The auth-spike counter (`_AUTH_FAILURE_WINDOW`) defaults
to **in-process** — a single-process best-effort "this process just saw a burst" signal,
not a durable security record (the audit log via `_audit()` already *is* the durable
per-denial record; this only decides when a burst of denials is itself worth one
dedicated event). Under N replicas the in-process counter is wrong by
construction (each replica sees only its own share of the burst) — `AV_AUTH_SPIKE_BACKEND=redis`
(default `memory`) switches to a Redis-backed atomic counter for exactly that topology;
see the HA Contract below. The window clears
the moment it trips, so one burst raises exactly one anomaly rather than one per
subsequent failure — a consumer wanting a per-request feed already has the audit log for
that.

**Stop:** `mass_rewrite`'s file-count-based heuristic and `metric_jump`'s fixed ratio are
both context-free (a canary suite's own thresholds are far more precise, per-metric
signals — this is a cheap, dependency-free coarse net over train/eval commits that never
went through a canary at all). No statistical baseline/rolling-average model backs
either; tightening them from a fixed constant to something adaptive is future work, not
attempted this cycle.

## Identity & Session Contract (migration 0011)

Identity moves from a `.env` JSON blob (`AV_API_TOKEN`/`AV_AUTH_USERS`, still fully
supported, unchanged) into the database — `tenants`/`users`/`user_identities`/`groups`/
`roles`/`role_bindings`/`api_tokens`/`sessions`/`sso_providers` (migration `0011`, 6
built-in roles seeded with `tenant_id=NULL`/`builtin=True`). `identity.py::Principal` is
the one resolved-identity object every code path downstream uses; `resolve_db_token()`/
`resolve_session()` look up `sha256(token)` against `api_tokens`/`sessions` — the raw
credential is NEVER stored, only its hash. A small TTL cache (`AUTH_CACHE_TTL_SECS`,
default 30s) avoids a DB round trip on every request; a revoked token can still
authenticate on a replica that already cached it until that TTL expires (documented
residual risk, `development/threat-model.md` T17).

**Additive by construction**: an unconfigured deployment (no DB tokens ever minted) is
byte-identical to a `.env`-only setup — `.env`-based auth resolves first and is
untouched; `identity.py` only activates for a bearer value that doesn't match
`AV_API_TOKEN`/`AV_AUTH_USERS` and DOES hash-match a live `api_tokens`/`sessions` row.

**Verified:** `tests/test_rbac.py` (all 5 resolution paths, cache TTL/invalidation),
live 403/revocation proofs in `tests/test_server.py::TestApiTokens`.

## RBAC Contract

`require_scope()` keeps working exactly as before — every existing
call site, every existing token. `identity.Principal.scopes` for a DB-backed token is the
union of the token's own explicit `scopes` and every permission granted by its
`role_bindings` (tenant-scoped or project-scoped). Remote admin surface: `/api/tenants*`,
`/api/users*`, `/api/roles*`, `/api/role-bindings*`, `/api/tokens*` (all `admin`-scoped),
and the CLI groups `av tenant`/`av user`/`av role`/`av token` — the thing that removes
"you need shell access to the Docker host to add a user," which the OSS `av auth` path
still requires by design.

Six admin routes (`POST /api/admin/gc`, `GET`/`DELETE
/api/admin/audit`, `/api/admin/audit/export`, `/api/admin/webhook-deliveries*`)
require `admin` — additive-safe because a
token with no explicit `scopes` still resolves to `["*"]`, so no already-working token loses access.

**Verified:** `tests/test_server.py::TestTenantsUsersRoles`/`TestApiTokens` (live, real
Postgres) — role-binding-derived permissions, token-explicit-scope permissions, revoked/
suspended-user cascades, `test_admin_routes_still_open_for_legacy_tokens`.

## Tenancy Isolation Contract (migrations 0012–0015)

Master switch: `AV_TENANCY_ENFORCE` (server env var, default `0`) — off, every route
behaves as if tenancy didn't exist, no exceptions. Three independent layers when on:

1. **Application guard** — `_enforce_project_tenant`, a GLOBAL FastAPI dependency
   (`app = FastAPI(..., dependencies=[Depends(_enforce_project_tenant)])`) rather than a
   per-route one — chosen after finding live that `BaseHTTPMiddleware` sees an EMPTY
   `request.path_params` before routing (so it can't resolve a path-parameter
   `project_id` there), while a global dependency runs after routing with path params
   populated. Unknown project + write → claimed for the caller's tenant (first writer
   owns it, preserving `av init`'s zero-ceremony flow). Known project, foreign tenant,
   write → `403 tenant_denied` (exit 22) — never a silent 404, which would risk losing
   staged work under offline-resilience semantics. Known project, foreign tenant, read →
   bare `404` (a 403 would be an enumeration oracle).
2. **Postgres row-level security** — the backstop for a route that forgets its own
   guard. `tenant_id = COALESCE(NULLIF(current_setting('app.tenant_id', true), ''),
   '<default-tenant-uuid>')` on every RLS-enabled table (fail-CLOSED: an unset GUC reads
   as the default tenant, never "no filter"). The GUC is re-applied via a SQLAlchemy
   `after_begin` listener — NOT a one-shot `SET LOCAL` at session creation — because a
   single HTTP request can open more than one Postgres transaction (`update_ref`'s
   lost-race commit-and-raise, `prune_audit_log`'s two commits), and a one-shot `SET
   LOCAL` would silently stop applying after the first of those.
3. **The `av_app` non-superuser role (migration `0015`)** — the reason layer 2 is a REAL
   backstop and not just a documented aspiration. Postgres unconditionally exempts
   SUPERUSERS from row-level security, `FORCE ROW LEVEL SECURITY` included — and
   `av_user` (this repo's own `docker-compose.yml` role) is one, simply because the
   official `postgres` image grants superuser to whatever `POSTGRES_USER` names.
   `AV_APP_DATABASE_URL` (optional, additive) routes ordinary request-serving sessions
   through `av_app` instead — granted exactly SELECT/INSERT/UPDATE/DELETE, nothing more.
   Migrations and the two legitimately cross-tenant background workers
   (`_webhook_retry_worker`, `run_garbage_collection`) keep using `DATABASE_URL`/
   `av_user` (DDL rights, and the GUC-based `app.bypass_rls` escape hatch — a software
   boundary, not a second Postgres role, since a real managed Postgres app user won't
   always hold `CREATEROLE`). **Live-verified**, not just unit-tested: a raw SQL probe
   connected AS `av_app` with only `app.tenant_id` set, no application code involved at
   all, sees exactly one tenant's rows — see `tests/test_server.py::TestHardTenancy::
   test_rls_actually_filters_now_for_the_non_superuser_role`.

**Known, explicitly out of scope this pass**: per-tenant CAS object storage
isolation — migration `0014` widens `objects`/`trees`' primary keys to include
`tenant_id` (the schema prerequisite), but physical per-tenant storage separation and a
per-tenant Bloom filter are NOT built; cross-tenant content-addressed deduplication still
happens today (`AV_CAS_ISOLATION=shared`, the only mode that exists). Building the
storage-separation half without ALSO fixing the global existence-check/Bloom-filter/GC
sweep together risked real data loss (tenant B's upload silently skipped because tenant
A's identical-content object already "exists" globally) — see that migration's own
docstring.

**Verified:** `tests/test_server.py::TestHardTenancy` (5 live tests against real
Postgres, two real tenants provisioned via the real `/api/tenants`+`/api/tokens` routes,
not fixture shortcuts) plus `tests/test_tenancy_coverage.py` (static: the dependency is
genuinely global, takes no eager DB param so `/api/health` stays DB-free, and
`AV_TENANCY_ENFORCE` defaults off).

## High Availability Contract

Three in-process-state hazards fixed, each opt-in (default `memory`, byte-identical to
a single replica's behavior under N=1):

| Hazard | Fix | Flag |
|---|---|---|
| Webhook retry worker double-delivers the same due row across replicas | `.with_for_update(skip_locked=True)` on the due-deliveries claim query (the same pattern the ref-update path already uses) | Always on (no flag — a correctness fix, not a trade-off) |
| Rate limiter enforces its configured limit N× under N replicas (each has its own in-process dict) | `RedisWindowRateLimiter` — one atomic `INCR`+`EXPIRE` Lua script, fails OPEN on a Redis error (same posture as the Bloom filter's own fail-open design) | `AV_RATE_LIMIT_BACKEND=redis` |
| Auth-spike counter is per-process, so a distributed burst never trips the threshold | Same Lua-script counter pattern | `AV_AUTH_SPIKE_BACKEND=redis` |

`docker-compose.ha.yml` — nginx least-conn LB (passive health checks via `max_fails`/
`fail_timeout`; OSS nginx has no active-check module, stated plainly rather than implied)
in front of 2 stateless engine replicas, a real Postgres primary + streaming-replica
(`pg_basebackup -R`, genuine hot standby — not a second independent database), and a
Redis primary + replica. `scripts/ha_drill.sh` is the real, locally-run proof: concurrent
pushes through the LB, `docker kill` one replica mid-batch, assert zero failed pushes;
a webhook target that fails its first 2 attempts proves EXACTLY 3 total deliveries across
both replicas' retry-worker loops (not 4+, which would mean `SKIP LOCKED` regressed); 20
rapid requests against a `6/minute` limit prove the Redis backend caps at 6 successes
total, not up to 12 (2 replicas × 6).

A Helm chart (`deploy/helm/aether-vault/`) ships alongside — `helm template | kubeconform
-strict` schema-verified (CI job `helm-lint`) across 4 representative value
permutations, honestly labeled as NOT drilled against a real running cluster (a stated
scope decision, not an oversight — see the chart's own README).

**Verified:** `scripts/ha_drill.sh` (real, run locally against the actual HA compose
topology — not simulated) plus `tests/test_rate_limit.py`'s `RedisWindowRateLimiter`
suite (7 tests against a fake async Redis client).

## Backup & Disaster Recovery Contract

`av admin backup create/verify/restore` (`av_areas/governance/server/service/backup.py`) — `pg_dump -Fc` + a gzip'd CAS
objects tar + a `backup-manifest-1.0` manifest (sha256/bytes of both parts, alembic head,
tenant list, approximate row counts via `pg_stat_user_tables.n_live_tup`, never a
COUNT(*) sweep). Deliberately requires an EXPLICIT `--database-url`/`--db-container` —
no auto-detection of "the local docker stack" the way `av auth` does, because an
auto-detecting destructive command (`restore` can overwrite a real database) is a real
incident class (see `development/CHANGELOG.md` Phase 60).
`restore` refuses a non-empty target without `--force`, then runs the same schema-healing
path (`init_db()`'s own `_apply_schema`) the server's own boot uses, so a backup taken on
an older migration chain still lands at the current build's head.

**Verified:** `scripts/e2e_scenario.sh` Phase U (gated `AV_E2E_DR=1`) — a REAL destroy
(`DROP SCHEMA public CASCADE` + wiping the CAS directory) and restore, asserting the
pre-destruction commit and its ref both read back byte-identical, with the actual
wall-clock restore time printed as this run's measured RTO. `tests/test_cmd_admin.py`
covers argument validation, manifest tamper-detection, and the force-refusal contract
with mocked subprocess calls (no Postgres/Docker needed for that layer). See
[`docs/operations/dr.md`](../docs/operations/dr.md) for the measured-RTO/stated-RPO distinction.

## Audit Log Hash-Chain Contract (migration 0016)

Makes `SECURITY.md`'s audit-logging claim true. `audit_log` gains `chain_hash` (NOT
NULL) and `signature` (nullable). Unlike `policy_packs`' `prev_id`+`chain_hash` (a
CLIENT-chosen previous pack), audit rows have no `prev_id` column at all — they chain
purely by `id`'s own natural monotonic order (an autoincrement primary key), computed
by `audit_chain.compute_chain_hash(prev_hash, ts, username, action, project_id,
status_code, details)` — a canonical, sort-keyed JSON hash, one function shared by the
migration's historical backfill and the runtime listener so the two formulas can never
drift apart.

**Populated entirely by a `before_flush` listener** (`database.py::_chain_audit_log`),
never by `_audit()`'s ~60 call sites themselves — the same "populate automatically
without touching call sites" pattern `_populate_tenant_id` already established.
`_audit()`'s only change is stamping a transient `_chain_seq` counter onto each new row
at CREATION time, so multiple audit rows added within the SAME flush (a handful of
routes audit twice in one request) chain against each other in the order they were
actually created — `session.new` itself has no ordering guarantee.

**Concurrency, solved explicitly, not left implicit.** Two concurrent requests both
auditing at once could otherwise both read the same "last chain_hash" and both compute a
hash chained from it — a genuine fork, reasoned through before writing the listener, not
after finding it broken. `pg_advisory_xact_lock` (transaction-scoped, auto-released at
commit/rollback) serializes ONLY that narrow read-then-chain-then-insert sequence across
concurrent transactions; nothing else in either transaction is affected.

**Historical backfill, and its honest limit.** Migration `0016` computes a real
chain_hash for every pre-existing row by walking the table in `id` order — not a
null/placeholder value. This does NOT and CANNOT prove a pre-existing row wasn't already
tampered with before the migration ran (no retroactive backfill can prove that, for any
scheme) — what it DOES establish is a complete, gap-free chain across the WHOLE table
from that point forward, old rows included. A legacy volume adopted straight to head
(never walking through `0016` itself) gets the identical backfill via
`database.py::_heal_audit_chain_hash`, which reuses the SAME `compute_chain_hash`.

**Signing is optional and additive** (`audit_signing.py`, deliberately SEPARATE from
`av_core/signing.py`'s per-repo commit-signing keys — this is one server-wide keypair,
not one per repo). `AV_AUDIT_SIGNING_KEY_PATH` unset (default): every row's `signature`
stays NULL, chain verification is unaffected. Set: the server generates a keypair on
first boot (never regenerates over an existing one) and signs every new row's
chain_hash. `GET /api/admin/audit/verify` (± `since_id` for incremental re-checks) walks
the chain and reports the first break plus how many present signatures verify against
`GET /api/admin/audit/public-key`; `av audit verify` is the CLI surface, and
`av audit verify --export FILE` verifies OFFLINE from a local export — genuine
independent verification using ONLY `av_core.audit_chain`'s dependency-free formula,
never asking the server to grade its own homework.

**Verified:** `tests/test_server.py::TestAuditChain`/`TestAuditSigning` (live, real
Postgres) — an untampered chain verifies ok, a directly-tampered row is caught at the
exact broken id, two audit rows written in the SAME flush still chain correctly, and a
configured signing key produces signatures that verify against the published public key.

## Metrics Contract

`GET /api/metrics` — hand-rolled Prometheus text exposition, the same "no new
dependency" judgment call `rate_limit.py` already made for its own limiter
(`metrics.py`). `admin`-scoped like every other observability route in this file; a
Prometheus scrape config points `bearer_token`/`bearer_token_file` at an admin-scoped
token from `av token create`.

**Registered as the OUTERMOST middleware layer, deliberately** — `collect_metrics` is
the LAST `@app.middleware("http")` registration in `server.py`, and Starlette applies
these in REVERSE registration order (registration order documented at server.py's own
"auth → CORS → rate limit" comment; runtime order is the reverse). Being outermost means
it observes EVERY request end to end: a 429 from the rate limiter, a 401 from
`require_token`, and every real route response all get timed and counted — a metrics
layer that only saw successful routed requests would silently miss exactly the failure
modes an operator most wants visibility into. It reads `response.status_code` and
`request.scope.get("route")` (populated by Starlette's router DURING `call_next()`,
visible by the time it returns) but never touches a header or the body, so it cannot
interact with the auth/CORS header-ordering fragility this file's own comment already
flags — purely read-only bookkeeping.

Exposes: `av_http_requests_total` (by method/path-template/status-class),
`av_http_request_duration_seconds` (a 9-bucket histogram), `av_requests_by_tenant_total`
(only once a request's tenant is resolved), `av_webhook_queue_depth` (a live snapshot,
not a counter), and `av_db_pool_checked_out` per pool. **Per-process only, honestly** —
like the in-process rate limiter's own documented N-replica caveat, a real multi-replica
deployment scrapes each replica independently; this file makes no attempt to aggregate
across replicas. See `docs/operations/slo.md` for what this does and does not yet back.

**Verified:** `tests/test_server.py::TestMetrics` (live) — the endpoint renders valid
Prometheus text, correctly counts a known number of requests by path/status, and reports
webhook queue depth and DB pool state.

## Per-Tenant CAS Isolation Contract

Completes the schema prerequisite migration `0014` shipped (widening `objects`/`trees`'
primary keys to include `tenant_id`) with the actual feature: `AV_CAS_ISOLATION`
(`shared` default / `isolated`) controls whether tenants share one dedup domain or get
physically separate storage. **Shipped as one complete package, never partially** — the
design review that scoped migration `0014` explicitly flagged that shipping physical
separation WITHOUT also fixing the existence-check/Bloom-filter/GC-sweep pieces together
would be a real data-loss bug (a global "already exists" check silently skipping a
second tenant's upload); this contract is that complete package.

**Shared mode (default) is untouched, byte-for-byte.** Every existence check
(`upload_object`/`head_object`/`POST /api/sync/batch-objects`/`build_merkle_tree`/
`_object_exists`, the last one shared by ~10 RSI-artifact routes) stays completely
unfiltered by tenant — a global check across every tenant IS what "shared" means, and
every deployment already depends on it for cross-tenant dedup. The
`cas_tenant_id` each of these functions now threads through is simply `None` whenever
`AV_CAS_ISOLATION != "isolated"`, which every storage/cache method treats as "do exactly
what I always did."

**Isolated mode** resolves `_cas_tenant_id(request)` (the caller's real tenant,
`_principal(request).tenant_id or DEFAULT_TENANT_ID`) and threads it through:
- **Storage** (`storage.py`): `objects_dir/<tenant_id>/xx/yyyy...` instead of the flat
  `objects_dir/xx/yyyy...`. Reads check the tenant-scoped path FIRST, then fall back to
  the flat legacy path — an object uploaded before a deployment (or a specific upload)
  went isolated keeps serving with zero migration step, zero downtime.
- **Bloom filter** (`redis_cache.py`): a per-tenant filter name
  (`av:hash_filter:<tenant_id>`); existence checks consult the tenant's own filter first,
  then the global one (same legacy-fallback reasoning as storage).
- **DB existence checks**: every `select(DBObject)...where(hash==h)`-shaped query gains
  a `tenant_id` predicate — audited exhaustively, not spot-checked, across
  `upload_object`, `head_object`, `check_objects_batch`, `build_merkle_tree`'s
  tree-exists check, and `_object_exists` (and therefore every one of its callers:
  improver versions, change sets, policy packs, canary results, eval suites, plans,
  lessons, tool manifests, action logs).
- **GC** (`run_garbage_collection`): the mark phase ALWAYS computes per-tenant alive
  sets now (`alive_by_tenant`), regardless of mode — shared mode's dead-computation uses
  their UNION (mathematically identical to shared mode's own flat computation, since a
  tenant's own commits only ever reference trees that SAME tenant fully wrote, per the
  single-materialization-path invariant); isolated mode's dead-computation uses each
  row's OWN tenant's alive set specifically. Using the union for isolated-mode dead-
  computation would be WRONG (could delete a row a different tenant still references);
  using per-tenant sets for shared-mode dead-computation would ALSO be wrong (shared
  mode's one DBObject row can be referenced by a tenant that isn't the row's own
  `tenant_id`, since shared-mode dedup means only the first uploader's row exists at
  all) — the two modes need genuinely different sweep logic, not a shared shortcut. The
  physical sweep walks BOTH the flat layout (against the flat union) and the
  tenant-scoped layout (against each tenant's own alive set) unconditionally — the
  tenant-scoped glob simply matches nothing on a deployment that's never used isolated
  mode.

**Consequence, stated honestly:** isolated mode loses cross-tenant deduplication
entirely — identical bytes held by *k* tenants are stored *k* times. Intra-tenant
dedup — the product's actual headline claim (identical layers across fine-tune epochs,
identical chunks across saves) — is completely unaffected in either mode.

**Verified:** `tests/test_server.py::TestPerTenantCAS` (live, real Postgres, two real
tenants) — identical content from two tenants both succeed (not a false 409) and stay
independently readable and HEAD-able; a SECOND upload of the same content by the SAME
tenant still correctly 409s (isolation doesn't weaken intra-tenant dedup); the two
tenants' files are physically separate paths on disk; a batch-objects check correctly
reports "missing" for a tenant that never uploaded the content; and — critically — a
control test with NO isolation fixture applied proves shared mode's global dedup 409 is
completely unchanged.

## SSO Contract

OIDC (authorization-code + PKCE) and SAML 2.0, converging on ONE shared provisioning path
(`sso_common.py::upsert_user_from_claims`/`issue_session`) so JIT provisioning, group→role
mapping, and session issuance exist once, not once per protocol. Each protocol's own
module (`sso_oidc.py`/`sso_saml.py`) does only protocol mechanics — claim extraction,
signature/replay validation — never policy.

- **`sso_providers.config`** (migration 0011's own table, unused until now) holds
  per-provider settings: `issuer`/`client_id`/`client_secret` (OIDC),
  `idp_metadata_url`/`idp_metadata_xml` (SAML), `claims` (email/name/groups attribute
  names), `jit_provisioning` (bool, default off), `group_role_map` (`{group_name:
  role_name}`). `client_secret` is Fernet-encrypted at rest (`sso_crypto.py`, keyed by
  `AV_SECRET_KEY`) — provider creation is REFUSED with a 422, not silently stored in
  plaintext, when a secret is present and no key is configured.
- **OIDC** (`sso_oidc.py`): `/login` builds a PKCE challenge + nonce, signs the round-trip
  state into an HMAC-SHA256 cookie (`AV_SECRET_KEY`-keyed, 10-minute TTL — no server-side
  session storage needed for the redirect itself). `/callback` validates cookie==query
  state, exchanges the code, and validates the ID token FULLY: signature against the IdP's
  live JWKS (`PyJWKClient`), issuer, audience, expiry, and nonce (replay protection for
  this specific attempt) — every one of these is independently exploitable if skipped, not
  a defense-in-depth nicety.
- **Device-code flow** (`device_flow.py`): a browser redirect is the wrong UX for a
  terminal (`av login`). Redis-backed (`av:device:*`, TTL'd), NOT a new DB table — a
  device code is inherently short-lived and ephemeral, the same shape this codebase
  already uses for the Bloom filter and rate-limit counters. Approval is single-use: a
  successful poll deletes the Redis record immediately, so a session token can never be
  collected twice even under a client retry.
- **SAML 2.0** (`sso_saml.py`, `pysaml2`, the optional `[saml]` extra — imported at
  MODULE level deliberately, so `server.py`'s `try/except ImportError` around mounting it
  is the ONLY place absence is handled; a deployment without the extra simply never has
  these routes mounted, a 404 not a crash). `parse_authn_request_response` gets signature
  verification, `NotBefore`/`NotOnOrAfter` conditions, and audience restriction FOR FREE
  from the library — the actual reason to use a real SAML library rather than hand-rolled
  XML parsing. `allow_unsolicited=True` supports IdP-initiated login (the common
  enterprise case — a user clicks a tile in their IdP's own dashboard, with no preceding
  SP AuthnRequest to correlate against), which means pysaml2 has no InResponseTo to key
  replay protection off of — a Redis-backed assertion-ID dedup (`SET NX`, the atomic
  test-and-set that makes it a real guard, not a check-then-set race) is this module's own
  addition on top.
- **Single logout** (`GET …/sls`, redirect binding): an IdP's LogoutRequest needs no credential and is accepted only
  with a valid RSA-SHA256/384/512 signature from the provider's metadata certificates over the query string as sent, this
  SP's URL as `Destination`, an `IssueInstant` within five minutes and an unused ID; it revokes only that provider's
  users and answers with an unsigned LogoutResponse. Without `SAMLRequest` the route needs a `user:write` credential.
- **JIT provisioning** is opt-in PER PROVIDER: off means an unknown (provider_id, subject)
  pair is rejected outright (`SsoProvisioningError("jit_disabled", ...)`) rather than
  silently creating a user — exactly the fail-closed default an enterprise buyer expects.
- **Group→role mapping** (`sync_groups_and_role_bindings`): mirrors the IdP's CURRENT
  group list onto `groups`/`group_members` wholesale on every login — a group the user is
  no longer in has its membership row removed immediately, which (see the RBAC fix below)
  means their effective permissions shrink on next resolution, not just their group list.

**A real, load-bearing fix shipped alongside this contract, not a new feature of it:**
`identity.py::_permissions_for_subject` never actually expanded through group membership
for a `subject_type == "user"` principal — `DBRoleBinding`'s own docstring always promised
"unions every binding's role's permissions that apply to the resolved subject", but a
group-typed binding was silently inert unless the SUBJECT resolving permissions was itself
the group (never true for an actual login). This made the entire group→role mapping above
— and SCIM's group sync below — inert by construction before this fix landed. Fixed by
adding a `subject_type == "user"` branch that additionally resolves through
`DBGroupMember` via a live subquery, so a group a user is removed from stops granting its
role's permissions on the very next request, with no separate role-binding cleanup needed.

**Verified:** `tests/test_server.py::TestGroupRoleBindingGrantsUserPermission` (live, real
Postgres) — a user with NO explicit scopes and NO direct role binding of their own
inherits `reviewer`'s permission entirely through a group SCIM put them in and a role
bound to that group; removing them from the group via SCIM's own PATCH immediately
revokes it. `TestSsoCrypto` — secret encrypt/decrypt/mask round trip, and a live proof
the plaintext secret never appears in the `sso_providers` row on disk. `TestDeviceFlow` —
create/approve/poll round trip and single-use collection. OIDC/SAML protocol handling
itself (PKCE, JWKS verification, SAML signature/conditions) is implemented and exercised
against this server's own routes; NOT yet driven end-to-end against a live external IdP
in this environment — see `VERSIONING.md`'s known-limitations note under SSO/SCIM.

## SCIM 2.0 Contract

`/scim/v2/*` (RFC 7643/7644) — its own module of the accounts area (`av_areas/accounts/server/scim.py`), registered
with the area's other routes.

- **Auth**: a dedicated `api_tokens` row carrying the `scim` scope (`av scim token
  create`) — a provisioning credential, deliberately separate from any human session.
  Resolved by the SAME `require_token` middleware/`Principal` machinery as every other
  scope in this codebase; `scim.py` does not import `server.py` — it mirrors `require_scope()`'s exact
  wildcard/no-scopes-means-`"*"` posture locally instead.
- **Error envelope**: the SCIM standard shape
  (`urn:ietf:params:scim:api:messages:2.0:Error`), deliberately NOT this codebase's own
  `av` JSON envelope — a documented exemption from that convention, since SCIM is a
  foreign, versioned wire format an IdP parses by spec.
- **Deprovisioning is a suspend, never a hard delete** — both `PATCH {"active": false}`
  (the shape Okta/Entra actually send) and a literal `DELETE` — matching
  `av_areas/accounts/server/users.py::suspend_user`'s own established convention: audit history and
  commit/run authorship attribution must survive a deprovisioned user. Sessions are
  revoked immediately either way, so a deprovision takes effect at once, not on next
  token expiry.
- **Idempotent-safe create**: a repeat `POST` for an existing `userName` returns 409
  `uniqueness`, never a silent duplicate or a silent 200 — the standard SCIM client
  behavior on 409 is to fall back to GET+PATCH, which is what makes an IdP's own retried
  provisioning sync converge on one row.
- **Filter support**: `<attr> eq "value"` only (`userName`, `externalId`, `emails.value`
  for Users; `displayName`, `externalId` for Groups) — the two attributes SCIM's own spec
  calls out as required-to-support, and what real IdPs actually send. Full SCIM filter
  grammar (`and`/`or`, `ne`/`co`/`sw`) is NOT implemented.
- **Audit coverage**: every mutating SCIM route calls a LOCAL `_audit()` helper (same
  shape as `server.py`'s own, duplicated rather than imported for the same circular-import
  reason as the scope check above) — `tests/test_audit_coverage.py`'s sweep, which looks
  for the literal `_audit(` substring in a mutating route's own source, covers these
  routes exactly like every other one in this codebase, not via a documented exemption.

**Verified:** `tests/test_server.py::TestScim` (live, real Postgres) — ServiceProviderConfig/
ResourceTypes discovery, User create/get/list/filter, 409-on-duplicate-create,
PATCH-active-false-suspends-not-deletes, PUT-reactivate, DELETE-suspends-not-deletes,
Group create/PATCH-add/PATCH-remove-members/delete, and scope enforcement (a
`read`-only token is denied). `TestGroupRoleBindingGrantsUserPermission` above is SCIM's
own most important integration proof — a group SCIM creates and populates actually grants
its bound role's permissions to its members, end to end.

## Research Toolkit Contract (v1.8.0)

- **Head-command rule.** Domain tools live under `av aero|physics|math|quant <verb> [--flags]`
  (never a third level), general tools stay top-level, and each head has a pip extra of the same
  name. Heavy libraries are imported inside function bodies; `tests/test_import_graph.py` pins
  the top-level command list and what hot paths may load.
- **Recording.** Anything written to history goes through `core.commit_scoped_paths`
  (`recording.record_report` for report-plus-metrics), so the single commit writer is unchanged.
  Metric names are `<domain>.<key>`; a unit lives in a `<key>__unit` sibling.
- **Reading committed bytes.** `core.materialize_file(target_root=)` writes a committed file into a
  temp root instead of the working tree and `core.read_committed_to_temp` wraps it; `inspect REF:path`
  and `diff --content` use it, so there is still one restore path.
- **Profiles.** `perfprofile.py` supplies the lowest-precedence defaults for the threading, staging
  and device knobs: flag > env var > `.av/config` > profile > built-in default. A profile applies only
  when chosen (`AV_PROFILE` or `av hardware profile --set`); nothing switches silently.
- **Migration manifest.** `av migrate export` writes `manifest.json` (`tool`, `av_version`, files with
  sha256 per area: `repo`, `av_home`, `claude`) next to `repo.bundle`; import verifies every hash
  before writing and `verify` re-hashes all areas. Secrets are skipped unless `--include-secrets`.
- **Sweeps and reproducibility.** `.av/sweeps/<id>.json` holds sweep state (atomic writes, local-first);
  `av env snapshot` gains an unhashed top-level `precision` block.

## Accounts, Plans and Billing Contract (v1.11.0, migrations 0020-0024)

- **One price formula.** `pricing.invoice_lines()` over `plans.json` plus the server's price book; website, CLI and billing use it. Money is whole cents, times naive UTC.
- **One plan decision.** `plan_rules.effective_plan()`: platform role > license > subscription > trial > free; `access_state()`: `active`, `grace`, `read_only`, `expired` (Lean `Plans`). `_enforce_plan_state` refuses writes of a read-only workspace with `plan_required` (exit 23).
- **Platform tables** (accounts, devices, owner keys, billing events, price book, …) have row-level security that only the system session passes; workspace tables are tenant-scoped.
- **Editions.** `AV_EDITION=cloud` refuses to start without tenancy, isolated storage, the restricted database role, a secret key, an HTTPS public URL and SMTP. A self-hosted server without a plan has no limits.
- **Client.** `accounts_store` holds several accounts with encrypted tokens and a PIN; a locked account queues commits (`account_locked`, exit 24). `plan_required` stops the queue and keeps everything.
- **Payments.** Stripe and Paddle behind one interface; the plan changes only from a verified webhook. `AV_BILLING_MODE=live` needs a passed `launch_check` in the price book (`launch_check.py`).
- **Cloud package.** `deploy/cloud/`: Caddy → `/api`,`/scim` to the registry, the rest to the web UI; nightly encrypted backups; `restore-test.sh`.

## Edition And Repository Format Contract (v1.14.0)

- **Edition.** `av_engine/editions.py` is the only place that says which commands, subcommands and options are AV Lite's.
  Effective edition: `AV_CLIENT_EDITION`, then `edition` in `~/.aether-vault/config.json`, then whether `av_main` is
  installed. A Main-only command in Lite answers `edition_required`; every registered command must be classified.
- **Lite runtime.** No daemon unless opted in, no network access unless a remote command runs, no default remote: a
  repository without `remote_url` commits locally and queues nothing; adding the first remote queues the whole history.
- **Repository format.** `repoformat.py`: both editions read and write the same `.av/`; `ensure_repo()` applies the
  format check. `localgc.py` keeps anything any `.av/` file names; `integrity.py` backs `av fsck`.
- **Verified transfer.** The registry keeps each commit's hashed bytes (`commits.payload`); `sync.normalize_commit_row`
  rebuilds the commit from them and refuses a mismatch. Object downloads go to `.part`, resume with `Range`, and are
  renamed only after their sha256 matches.

## AV Driver Contract (v1.15.0)

- Two cores, one behaviour (v1.16.0): `av_driver._core` and Python give the same answers and errors, and
  `core/nativecore.py` is the only place that chooses. A compiled callback never lets an exception escape.
- `av_driver` imports only `av_sdk.storage` from the rest of av (an AST test enforces it). There is one commit writer: overlays
  and write-back go through `core.commit_tree_changes`, which holds `RepoLock` and uses an in-memory index.
- One runtime process per user, started only through `ensure_runtime()`, which checks installed, enabled and switched on. It
  ends when idle; off and quiet states are files in `~/.aether-vault/driver/`.
- A mount is pinned to one commit. No byte is served before its hash matched; with a block list the unit is 1 MiB, otherwise
  the whole piece.
- The lock order is mount table, mount, node, piece, cache index; none is held during a download or a Python call.
- Decision rules are pure functions in `av_driver/rules/`, each modelled in `formal/AetherVaultFormal/Driver*.lean`.
- The Driver never holds `RepoLock` while serving reads; commits are roots for `gc --local`, so mounted data is not removed.

## Testing And Verification Map

| Surface | Test file(s) | Notes |
|---|---|---|
| CLI behaviors | `tests/test_cli.py`, `tests/test_cli_commands.py` | Command-level behavior incl. staging/commit flows |
| Clone/pull sync | `tests/test_sync.py` | End-to-end against an in-process fake registry (`FakeRemoteClient` serving reads from a live source repo) |
| Merge | `tests/test_merge.py` | Pure algorithm tests plus CLI-level merge behavior |
| C++ bindings | `tests/test_core.py` | `aether_core` hashing, split, chunking through pybind11 |
| Server live stack | `tests/test_server.py` | Real-wire tests against live Postgres + Redis; lazy skip on TCP reachability (not `importorskip`); includes two-repo E2E |
| HTTP client layer | `tests/test_client.py` | `VaultClient` behavior incl. error mapping |
| Registry primitives | `tests/test_registry.py` | Ref namespacing and project-scoped lookups |
| Stash / fs utilities / repl / graph / ui | `tests/test_stash.py`, `tests/test_fsutil.py`, `tests/test_repl.py`, `tests/test_graph.py`, `tests/test_ui.py` | Supporting-surface coverage |
| Runtime plumbing | `tests/test_docker_runtime.py`, `tests/test_update_check.py`, `tests/test_speedcheck.py`, `tests/test_tool_runner.py`, `tests/test_dependency_guards.py` | Container control, update checks, speed budgets, benchmark tool runner, optional-dependency guards |
| Plugins | `tests/test_plugins.py` | Callback + import paths with framework extras installed; seam-parity tests (seam vs SDK vs CLI, AV_RUN_ID + metrics flow) |
| Signed commits | `tests/test_signing.py` | Keygen/roundtrip/tamper/unsigned-ok + canonical-bytes golden fixtures + verify CLI; skips without the `[sign]` extra (CI plugin job installs it) |
| Dataset CDC matrix | `tests/test_dataset_cdc.py` | Boundary stability/determinism across every CHUNKABLE_EXT + `.avattributes` enforcement matrix |
| Semantic-diff/audit units | `tests/test_v122.py` | dedup_efficiency→.avh flow, avh schema-file validation path, audit-list param contract |
| Agent surface | `tests/test_v120.py`, `tests/test_av_sdk.py`, `tests/test_semdiff.py`, `tests/test_webhooks_cli.py` | Envelope/exit codes, SDK seam, semdiff math, webhooks CLI |
| RSI — CAS objects | `tests/test_casobj.py` | Canonicalization, id/round-trip, sign/verify, signing.py delegation guard |
| RSI — improver lifecycle | `tests/test_improver.py` | register/list/show/lineage/current/use, propose→review→apply→rollback, dual-gate promote, in-memory fake registry |
| RSI — canaries | `tests/test_canary.py` | Check evaluation against HEAD metrics (reuses the policy operators), offline degrade-gracefully reporting |
| RSI — freeze | `tests/test_freeze.py` | fail-open when unreachable, gate commands blocked/exempt, `av incident rollback` |
| RSI — policy packs | `tests/test_policy_pack.py` | Chain-hash computation, publish/show/log/verify, freeze gating |
| RSI — server routes (live) | `tests/test_server.py::TestImproverVersions/TestChangeSets/TestPolicyPacks/TestCanaryResults/TestProjectFreeze` | Idempotent create, 422s on unresolved object ids, the change-set transition state machine, chain-hash formula, scope 403s (`policy:write`/`admin`) |
| RSI — scopes | `tests/test_scopes.py` | `_parse_auth_users` scopes parsing (additive), `_scopes_for_identity` defaults, `require_scope()` allow/deny/audit against a stub session |
| RSI — eval registry | `tests/test_eval.py` | register/list/show/freeze, blind score+reveal, adapter add/list/run (subprocess contract, non-zero exit), scope denials |
| RSI — curriculum tasks | `tests/test_task.py` | propose/list/accept/reject, status filtering |
| RSI — run integrity | `tests/test_run_integrity.py` | `--kind scoring`'s env-snapshot+git-sha gate, `integrity-check`'s gap flagging and unrevealed-result exclusion |
| RSI — eval server routes (live) | `tests/test_server.py::TestImproverVersions` plus eval-suite/-result/-adapter/task route coverage | Frozen-suite 409, `scorer`/`eval:write` 403s, blind-result redaction, adapter/task CRUD |
| RSI — plans/budgets | `tests/test_plan_budget.py` | Plan validate/create/show/attach, budget set/show/attach/consume, exit-17 on exhaustion |
| RSI — branch-policy/auto-stop/scheduler | `tests/test_run_scheduler.py` | Advisory branch-policy recommendation ordering, plateau/divergence/NaN detection (both minimize/maximize directions), scheduler queue listing |
| RSI — reviewer gate + critiques | `tests/test_review.py` | Approve/reject, scope denial (403->20), self-review rejection, critique add/list/resolve/waive, terminal-state 409 |
| RSI — lineage/search/strategy/lessons/blackboard | `tests/test_lineage_strategy_lessons_blackboard.py` | Causal link record/list, structured cross-run search, strategy add/search/show, lessons update/show (incl. none-published), blackboard post/list/resolve, malformed-evidence validation |
| RSI — leaked-output regression guards | `tests/test_exit_codes.py::test_policy_denied_exits_16_json`, `tests/test_canary.py`/`tests/test_policy_pack.py`'s JSON-mode exit assertions | No command may leak text after its JSON envelope, or disagree between text/JSON mode on an exit code, on a DENY/FAIL outcome specifically |
| RSI — sandbox protocol + manifests | `tests/test_sandbox.py` | Manifest load/save/corrupt-fallback, `verify_spec_against_manifest` mount/network/gpu escalation checks, `get_driver` resolution for all four names + unknown-name rejection |
| RSI — sandbox drivers | `tests/test_sandbox_drivers.py` | `local` via real subprocess (success/failure/timeout/cancel/status-replay); `docker`/`kubernetes`/`slurm` via fake-subprocess contract tests (command construction, status parsing, cancel-only-when-running) — no daemon or cluster required |
| RSI — CLI + action replay | `tests/test_action_replay.py` | `av sandbox run/status/cancel/logs/queue`, `av tools manifest show/set/verify` (incl. `--publish`), `actionlog.py` round-trip, `av replay-actions` incl. `--execute` |
| RSI — server routes (live) | `tests/test_server.py` (sandbox-jobs/tool-manifests/action-logs routes) | `improver:write`-scoped mutations, id-lookup 404s |
| RSI — SDK surface | `tests/test_av_sdk_rsi.py` | Full propose→review→apply→canary→promote(deny)→review→promote(allow)→rollback→lessons loop via `av_sdk.Repo` alone; typed-error assertions for `budget_exhausted`/`review_required`/`unreachable_queued`; critique resolve/waive; freeze status/set |
| RSI — reference loop | `tests/test_rsi_loop.py` | Runs `examples/rsi_loop/agent.py::run_rsi_loop()` stack-free against an in-memory fake registry — the exact function a live run calls, proving the narrative's ordering and every denial without Docker |
| RSI — anomaly detection (live) | `tests/test_server.py::TestAnomalyDetection` | metric_jump/mass_rewrite on commit push, policy_change on pack publish, auth_spike on a 403 burst (and confirms below-threshold bursts stay silent) |
| RSI — WebUI Improver/Regression tabs | `webui/` Vitest: `ImproverPanel.test.tsx`, `CanaryPanel.test.tsx`, `RegressionPanel.test.tsx` | Loading/empty/error states, lineage + pending-self-edit filtering, pass/fail badge math, churn tally by status, anomaly-type labeling |
| Perf gate | `tests/test_perf_gate.py` | speedcheck synthetic probes, median-of-N vs. per-class budgets — CPU 2×, disk 3× (+1.5× more on Windows); fails only when the median AND ≥2/N samples exceed budget; `AV_PERF_BUDGET_MULTIPLIER` escape hatch; incl. semdiff, commit_staged, compute_status, log probes |
| Web UI units | `webui/` Vitest suite (`npm test`) | Components plus pure logic incl. `diffWeights` and `runDetail` (lineage chain + client-side tree-diff summary) |
| Web UI browser E2E | `webui/e2e/*.spec.ts` (Playwright, CI `webui-e2e`) | Seeded live stack: dashboard, weight-diff, and Protected-mode token gate |
| Product E2E scenarios | `scripts/e2e_scenario.sh` (CI `e2e-suite`) | Real CLI ↔ real server: merge collaboration, offline drain, legacy-volume upgrade, per-user auth attribution/revocation, zero-grace GC, SDK loop, event reactiveness, promotion policy, signed roundtrip (J), audit query (K) |
| Engine image | CI `e2e-engine-smoke` (Phase I) | Builds the consolidated image; proves role=all / role=server / role=webui dispatch + dual healthchecks |
| Packaging install smoke | CI `smoke-wheel-linux` / `smoke-sdist-windows` | Built artifacts installed into clean venvs; offline CLI roundtrip per OS |
| Cross-version compat | `.github/workflows/nightly.yml` | Full suite on py3.11–3.13 nightly + pre-release dispatch |
| Web UI lint + typecheck | `npm run lint` (`next lint --max-warnings 0`), `npm run typecheck` (`tsc --noEmit`) | CI steps in the webui-tests job; `.eslintrc.json` extends `next/core-web-vitals` |
| Web UI E2E | `webui/e2e/dashboard.spec.ts`, `webui/e2e/weight-diff.spec.ts` | Playwright against a real compose stack, seeded by `webui/e2e/seed_data.py` |
| Cross-tool performance | `benchmarks/` | Nine benchmarks vs Git LFS / DVC / MLflow; captured numbers in `development/BENCHMARKS.md` |
| Schema chain | `tests/test_migrations.py` + live assertions in `tests/test_server.py` | Static chain/DDL checks run everywhere; upgrade + legacy-heal paths need Postgres |

CI parity has one bespoke guard: `scripts/check_eager_annotations.py` scans for annotations referencing names imported later in the file, resolving the command modules' shared-prelude star-imports (`from .core import *`) so public core names don't false-positive. The trap it guards: on Python ≤ 3.12 annotations evaluate eagerly at def time, so an annotation-before-import dies with `NameError` at collection — but on 3.14 (PEP 649 deferred annotations) the bug is invisible locally and explodes only in CI's 3.10 runners. Exactly that broke `tests/test_merge.py` in GitHub Actions once; see [Probleme.md](Probleme.md).

Two collection-side facts keep every invocation style working: `pyproject.toml` sets `[tool.pytest.ini_options] pythonpath = ["."]`, and `tests/conftest.py` owns shared fixtures plus the end-of-run skip-summary hook (skips-by-design print their bucket and the exact `docker compose up` command instead of a bare count). The pythonpath line was itself a CI fix — one entry covering every job instead of per-workflow churn.

Environment expectations for the live-server tier: `tests/test_server.py` skips cleanly when Postgres/Redis are unreachable (env vars `AV_TEST_DATABASE_URL` / `AV_TEST_REDIS_URL`), the CI `server-tests` job provisions both as service containers, and bare-metal uvicorn jobs must export a writable `AV_DATA_DIR` — the failure story behind that last one is in [infrastructure.md](infrastructure.md).

## Formal Verification Contract (v1.9.0)

The pure decision logic is specified in Lean 4 under `formal/AetherVaultFormal/` and tied to the running code three ways: (1) `GenCases.lean`
writes `tests/formal_cases/<target>.json` (with the spec's SHA-256) and `tests/test_formal_differential_*.py` run the real Python, or the
C++ `aether_core` for chunking, on those cases; (2) a drift test fails when a spec changes without regenerated cases; (3)
`formal/inventory.json` classifies every top-level function outside `cmd_*.py` as `spec:<Target>` or `excluded:<reason>`, with no backlog
bucket. Logic that was buried in commands or the server was extracted into importable modules first (the evaluation area's `rules`, `freeze_gate`,
`review_gate`, `revparse`, `refnames`, `authz`, `gc_mark`, and `src/cdc.h` for the chunker). `scripts/check_axioms.py`
allows only the standard Lean axioms and `av prove --check-sorry` forbids `sorry`. The map of what covers what is
`development/verification.md`; the safety modules are additionally mutation-checked (`scripts/mutation_check.py`, baseline
`development/mutation-baseline.json`) and fuzzed (`fuzz/`).
