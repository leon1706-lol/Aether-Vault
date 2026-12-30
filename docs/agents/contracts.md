# Published contracts

Aether-Vault treats these shapes as stable, versioned contracts — see `VERSIONING.md` for
what "stable" means in practice (additive-only within a MINOR, breaking changes only at a
MINOR boundary with a full deprecation cycle). Every shape below has a published JSON
Schema (draft 2020-12) shipped in the installed package at `av_cli/schemas/*.schema.json`,
loadable at runtime via `python.av_cli.core.load_contract_schema(name)` (works from a
checkout or an installed wheel — `importlib.resources` under the hood).

| Contract | Schema file | Produced by |
|---|---|---|
| JSON envelope | `envelope-1.0.schema.json` | Every `av --output json <command>` invocation |
| Semantic diff | `semdiff-1.0.schema.json` | `av diff --output json`'s `data`, `.avh`'s `semantic_summary`, `GET /api/runs/{id}/summary`'s `semantic_summary` |
| `.avh` handoff document | `avh-2.0.schema.json` | `av handoff` (writes `handoff.avh`), `Repo.handoff_dict()` |
| Event | `event-1.0.schema.json` | `GET /api/events` (each row of `data.events`) |
| Run | `run-1.0.schema.json` | `GET /api/runs/{id}`, each row of `GET /api/runs` |
| Webhook delivery body | `webhook-payload-1.0.schema.json` | The exact signed bytes POSTed to a webhook URL (verify against `X-AV-Signature`) |
| Improver version | `improver-1.0.schema.json` | `GET /api/improvers/{id}`, each row of `GET /api/improvers` |
| Change set | `change-set-1.0.schema.json` | `GET /api/change-sets/{id}`, each row of `GET /api/change-sets` |
| Policy pack | `policy-pack-1.0.schema.json` | `GET /api/policy-packs/{id}`, `.../latest`, each row of `GET /api/policy-packs` |
| Eval suite | `eval-suite-1.0.schema.json` | `GET /api/eval/suites/{id}`, each row of `GET /api/eval/suites` |
| Migration plan, manifest, report, certificate, events | `migration-*-1.0.schema.json` | `av migrate`; see [file formats](../integrations/formats.md) |
| Plugin manifest and plugin protocol | `plugin-1.0.schema.json`, `plugin-protocol-1.0.schema.json` | Plugin packages and the process that runs them |
| Tool manifest | `tool-manifest-1.0.schema.json` | `GET /api/tool-manifests/{id}`, `.../latest` — the index row; the manifest document itself is the referenced CAS object |
| Action log | `action-log-1.0.schema.json` | `GET /api/action-logs/{id}`, each row of `GET /api/action-logs` — the index row; the action list itself is the referenced CAS object |
| Backup manifest | `backup-manifest-1.0.schema.json` | `av admin backup create`'s `manifest.json`, read back by `av admin backup verify`/`restore` |

## Loading a schema

```python
from python.av_cli.core import load_contract_schema

schema = load_contract_schema("envelope-1.0")  # dict, ready for jsonschema.validate()
```

External tooling (not this repo) that only needs the raw files can read them directly from
an installed wheel's `av_cli/schemas/` directory, or from
`https://aether-vault.dev/schemas/<name>.json` (the `$id` in each file) once published
there.

## Stability policy

- **Additive only within a MINOR.** A new optional field, a new enum value that only
  appears in new documents, a new schema file — all fine in a PATCH or MINOR release.
- **Tightening a `required` list is additive too, IF every value the code has produced
  since the schema's own introduction already satisfies it.** `avh-2.0.schema.json`'s
  `semantic_summary`/`chunks` required-fields are an example: older documents missing
  them are backfilled by `handoff.py::_upgrade_handoff()` before validation ever sees them.
- **Removing a field, changing a field's type, or tightening in a way older real documents
  fail** requires a new schema file (bump the version in the filename, e.g. `run-2.0`) and
  a full MINOR-boundary deprecation cycle for the old one, exactly like any other contract
  change in `VERSIONING.md`.
- Every schema here is validated against **live** output, not hand-written fixtures — see
  `tests/test_contracts.py` (envelope/semdiff/avh, stack-free) and the schema-matching
  tests in `tests/test_server.py` (run/event/webhook-payload, need a live registry). A
  schema that no longer matches what the code actually emits is a test failure, not a
  silent drift.

**V1.6.3 additions, all additive:** `doctor.resources` (object, `null` without
`--resources`), `daemon status.peak_rss_mb`, `test.lowmem`; server `limit` maxima (a
value above the maximum is a `422`, previously silently honored), `limit`/`offset` on the
formerly unpaged list endpoints and on `/api/refs` (response shapes unchanged), `413`
from `POST /api/objects/{hash}` under `AV_MAX_UPLOAD_BYTES`; Prometheus gauges
`av_process_rss_bytes`/`av_process_peak_rss_bytes`; file schemas `rss-scoreboard-1.0`
(`scripts/rss_scoreboard.py`), `perf-history-1.1` (adds `rss_mb`; 1.0 files read
unchanged) and `benchmark-results-1.0` (`av benchmark --dump-results`, internal to
`--lowmem`). See `VERSIONING.md` → "v1.6.3 additive surfaces".

**V1.9.0:** `av prove` (dev-only, no JSON envelope, like `test`/`benchmark`) builds the Lean specs; the case files in
`tests/formal_cases/` are internal and carry a `spec_sha256`.

## Accounts and plans (v1.11.0)

Two exit codes matter to an unattended loop: `plan_required` (23) means a trial, subscription or license ended or a limit is
reached, and `account_locked` (24) means the account's PIN lock is on. Neither loses work: `commit` still saves and queues
(exit 0 with a `queued_reason`), and `av push` delivers once the cause is gone. Do not retry either in a loop; report it.

## Editions, repository format and integrity (v1.14.0)

Additive. Exit codes `format_unsupported` (25), `integrity_failed` (26) and `edition_required` (27). Agents can run AV Lite
(`pip install aether-vault-lite`): the JSON envelopes and the SDK are the same, and a Main-only command answers
`edition_required` instead of running. `av edition` returns `{edition, source, note, main_installed, packages,
low_memory_hint}`; `av capabilities` returns `{edition, software, repository, remote, account}`; `av fsck` returns
`{sound, corrupt, missing, unverifiable, remote_only, ...}` and repeats it in `error.data` when it fails.

## Storage contract and AV Driver (v1.15.0)

Additive. `av_sdk.storage` 1.0 (see the SDK page), exit codes `driver_required` (28) and `mount_failed` (29), and
`GET /api/health` gains a `driver` block `{range_reads, batch_download, workload_tokens, driver_policy}` that a client reads
before it asks for byte ranges. A client that ignores it, or a registry that never sends it, behaves as before.

## Object compression (v1.13.0)

Additive. `GET /api/health` gains `object_encodings` (`["avz1"]`), an upload may carry `X-AV-Object-Encoding: avz1` (the body is the
`avz1` form of the raw object; the id is still the sha256 of the raw bytes), and `av gc --compress|--decompress` returns
`{"ran": true, "local": true, "mode", "converted", "skipped", "bytes_before", "bytes_after"}`. A client that never sends the header, or a
registry that never advertises the field, behaves as before.

`GET /api/objects/{hash}` with `X-AV-Accept-Object-Encoding: avz1` may answer with `X-AV-Object-Encoding: avz1` and the
encoded body; without the request header the body is always the raw object. Compression is off by default;
`--compress/--no-compress` exists on `commit`, `push`, `pull`, `fetch`, `checkout`, `merge`, `watch`, `init` and `clone`,
and `av config --output json` reports `compression` as `on` or `off`.

## Where the underlying contracts are described in prose

`development/architecture.md`'s per-subsystem contract sections (Commit, Merge, Runs,
Events & Webhooks, Signed Commits, `.avh` v2, Semantic Diff) are the narrative explanation
of *why* each shape looks the way it does; this page is the machine-checkable shape itself.
