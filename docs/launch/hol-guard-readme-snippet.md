## Aether-Vault

Version control for model checkpoints and datasets. The Guard extension lets an agent commit, diff and promote
artifacts through Aether-Vault's JSON interface, with every promotion going through a policy gate the agent cannot
edit.

- Commands run as `av --output json ...` and always return one envelope (`ok`, `data`, `error`, `meta`).
- Offline-safe: a commit made while the registry is down is queued, never lost (`unreachable_queued`, exit 13).
- Install: `pip install aether-vault`. Source and docs: https://github.com/leon1706-lol/Aether-Vault
