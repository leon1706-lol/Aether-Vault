# aether-vault-plugin-sdk

Write plugins for [Aether-Vault](https://github.com/leon1706-lol/Aether-Vault): sources to migrate from and
destinations to export to. Standard library only. Licensed Apache-2.0, so your plugin keeps the licence you choose.

```bash
pip install aether-vault-plugin-sdk
```

| Part | What it is |
|---|---|
| `Source`, `Destination` | The adapter contract, version 1 |
| `Manifest` | `plugin.json`: kind, permissions, licence, how it was tested |
| `Context` | Settings, the approved connection, logging without secrets, progress, cancel, retry, resume marks |
| `Field` | The mapping table: what becomes of each source field |
| `protocol.serve` | The process protocol, for running apart from AV (any language can speak it) |
| `testing.SourceConformance` | The tests every adapter passes, AV's own too |

Start from [`template/`](template/): copy the folder, rename `av_plugin_example`, run `pytest`.

## Checking a migration certificate

`python -m av_plugin_sdk.certificate FILE` checks a Migration Integrity Certificate without Aether-Vault
(`pip install "aether-vault-plugin-sdk[certificate]"`). It reports any change and names the signing key.
