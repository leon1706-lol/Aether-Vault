## Editions

- `pip install aether-vault-lite`: AV Lite, local version control with no server or account.
- `pip install aether-vault`: AV Lite + AV Main (registry server, research tools, runs, policies, enterprise).
- `pip install "aether-vault-lite[migration]"`: AV Lite with every migration source (`av migrate`).

Upgrading from 1.13 or older: run `pip uninstall -y aether-vault` first, then install. If `av` already
fails after an in-place upgrade: `pip install --force-reinstall --no-deps aether-vault-lite`.
