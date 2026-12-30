# python/av_integrations/

Migration from and export to other tools, and the Plugin Store client. Ships in AV Lite.

| Path | Content |
|---|---|
| `migration/` | the engine: plan, state and journal, transfer and commit, the independent verifier, report, certificate, sync |
| `adapters/` | one module per source platform; each declares what it maps and how it was tested |
| `core/` | the shared HTTP client, transfer and limits |
| `bridges/` | Git LFS, DVC and MLflow storing their files in AV |
| `plugins/` | store index, signature checks, install and the isolated plugin process |
| `rules/` | pure decisions with Lean specs in `formal/AetherVaultFormal/` |

Rules: commits are written only through `av_cli.core.import_history`; a source is never written to or executed; the verifier
imports no adapter code. A new adapter passes the conformance classes of `av_plugin_sdk.testing`.
