# Compatibility

The sources and how each was tested are listed in [migration sources](../reference/migration-sources.md), generated from
the code. "Recorded answers" means the adapter was never run against a live account: check its result before relying
on it.

## Support and deprecation

The versions the tests run against are listed [with the sources](../reference/migration-sources.md#tested-versions).
A newer version of a source than the adapter knows is read with a warning; an unsupported one is refused with the
supported range. A deprecated interface keeps working for at least one minor version after the changelog announces it.
Old plans, manifests, certificates and plugins stay readable through all 1.x releases ([formats](formats.md)).

## Public contracts

| Contract | Defined in | Version | Checked by |
|---|---|---|---|
| Repository access | [Python SDK](../reference/sdk.md) | `av_sdk` | SDK tests |
| Commit and snapshot creation | [contracts](../agents/contracts.md) | 1.x | commit and golden tests |
| Content storage and pieces | [storage](../guide/storage.md) | repository format | integrity and format tests |
| Artifact metadata | [JSON schemas](../reference/json-schemas.md) | per schema | schema tests |
| Authentication and authorization | [security model](../operations/security-model.md) | 1.x | server and tenancy tests |
| Transfer and streaming | [remotes and sync](../guide/remotes-and-sync.md) | 1.x | transfer tests |
| Cancellation and timeouts | `av_plugin_sdk` context | 1 | conformance tests |
| Error handling | [exit codes](../reference/exit-codes.md) | additive | contract matrix |
| Migration state | [formats](formats.md) | `migration-*-1.0` | engine and kill tests |
| Plugin lifecycle | [plugin development](plugin-development.md) | manifest 1, protocol 1.0 | plugin tests |
| Filesystem integration | [AV Driver](../driver/index.md) | driver IPC 1.0 | driver tests |
| Provenance and lineage | [runs and lineage](../guide/runs-and-lineage.md) | 1.x | lineage tests |

## When a source changes

A Delta table whose reader version, or an Iceberg table whose format version, is newer than the ones listed by their
specifications is refused with the range that is read; a Delta table feature this version does not know is named as a
warning. Once a week a job compares the newest releases of the tools with the ones tested, and the public answers the
adapters read with the fields they expect, and opens an issue when something differs.
