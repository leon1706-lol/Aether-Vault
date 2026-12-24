# Compatibility with Lite and Main

The Driver uses only the versioned storage contract (`av_sdk.storage`), so it follows the repository format of the installed
av. It depends on `aether-vault-lite>=1.15,<2` and has its own version (1.0.0), changelog and `driver-v*` tags.

`av driver capabilities` shows what works here as the combination of four layers: the installed Driver, the local edition,
the repository and the remote. A feature needs all four.

| Needs AV Main | Why |
|---|---|
| `av driver kubernetes`, `av driver policy`, `av driver workload issuer`, `bind`, `unbind` | They act on the registry's tenants and rules |
| Commits to a remote project, run lineage | Registry features |

Without AV Main these exit with code 27. Without the Driver package, Driver commands exit with code 28 and name the pip
command.
