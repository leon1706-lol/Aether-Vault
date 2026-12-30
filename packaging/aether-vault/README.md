# Aether-Vault

**AV Lite + AV Main**: version control and a registry for machine-learning models, datasets and code.

```bash
pip install aether-vault          # AV Lite + AV Main
pip install "aether-vault[all]"   # plus every integration
pip install aether-vault-lite     # AV Lite only: local, no server, no account
pip install "aether-vault-lite[migration]"   # AV Lite with every migration source (`av migrate`)
```

This package adds AV Main (registry server, research tools, runs, policies, enterprise administration) on top of
[`aether-vault-lite`](https://pypi.org/project/aether-vault-lite/), which carries the `av` command, the storage engine
and the Python SDK. Both use the same repository format: a repository made with AV Lite opens in AV Main unchanged. **AV Driver**, a core feature, installs with it and opens any version as an ordinary folder that downloads only what a program reads; it stays off until you enable it.

`av migrate .` brings an existing Git, Git LFS, DVC or MLflow project over with its history; AV Main adds organisation-wide
migration and legal hold.

## Upgrading from 1.13 or older

Versions up to 1.13 shipped all code inside `aether-vault`. Upgrading in place lets pip delete the new code, so do it
in two steps:

```bash
pip uninstall -y aether-vault
pip install aether-vault
```

If `av` already fails after an in-place upgrade: `pip install --force-reinstall --no-deps aether-vault-lite`.

Documentation: <https://leon1706-lol.github.io/Aether-Vault/>. License: PolyForm Noncommercial 1.0.0.

## AV Driver

Installing `aether-vault` also installs AV Driver, which shows any version as an ordinary folder. It stays off until you
run `av driver enable`. See https://github.com/leon1706-lol/Aether-Vault/blob/master/docs/driver/index.md
