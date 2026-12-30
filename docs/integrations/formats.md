# Migration formats

The files a migration writes are published contracts. Their schemas are in `python/av_cli/schemas/` and listed in the
[JSON schemas](../reference/json-schemas.md) reference.

| File | Schema | Holds |
|---|---|---|
| `plan.json` | `migration-plan-1.0` | source, adapter, options, the revisions and branch tips, what is left out |
| `report.json` | `migration-report-1.0` | state of every item, health, meaning, warnings, personal-data counts |
| `manifest.json` | `migration-manifest-1.0` | every row of what arrived, the roots of the certificate |
| `certificate.json` | `migration-certificate-1.0` | the signed certificate |
| `log.ndjson` | `migration-event-1.0` | one line per step |
| `*.avref.json` | `avref/1.0` | a referenced file: where it is, its size and hashes |
| `*.avpkg` | `migration-package/1.0` | an [offline package](offline-package.md) |

## Who may change what

Only an AV release changes these formats, and only by adding in a minor version: a reader must accept fields it does not
know. Old plans, manifests, certificates and plugins stay readable through all 1.x releases. A field is announced as
deprecated in the changelog one minor version before anything stops writing it, and reading it keeps working.

The adapter contract (`av_plugin_sdk`) has its own version, independent of the migration engine.
