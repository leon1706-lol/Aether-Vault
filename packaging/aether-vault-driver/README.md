# aether-vault-driver

AV Driver, the optional system layer of Aether-Vault: open any version as a folder, read only what you need, keep a
verified cache, and load models into GPU memory. It installs with `pip install aether-vault` and with
`pip install "aether-vault-lite[driver]"`, and stays inactive until you enable it (`av driver enable`).

The decision rules live in `av_driver/rules/` as pure functions; each one is modelled and proven in Lean 4
(`formal/AetherVaultFormal/Driver*.lean`) and checked against generated cases by `tests/test_formal_differential_driver.py`.

Documentation: `docs/driver/`. Changelog: `CHANGELOG.md`.
