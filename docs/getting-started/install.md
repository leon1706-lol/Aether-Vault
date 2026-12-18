# Install

## The CLI

```bash
pip install aether-vault
av --version
```

Python 3.10 or newer. Prebuilt wheels carry the C++ core; without one for your platform, pip builds it from source and needs a
C++ toolchain and CMake.

## Extras

| Extra | Adds | For |
|---|---|---|
| `[dev]` | pytest, hypothesis, ruff, mypy, build tools | developing Aether-Vault itself |
| `[sign]` | `cryptography` | ed25519 commit signing (`av registry keygen`, `av verify`) |
| `[watch]` | `watchdog` | event-driven `av watch` |
| `[sci]` | numpy, h5py, scipy, pyarrow, meshio, astropy, pint | `av inspect`, `av units`, `av diff --content` |
| `[aero]` `[physics]` `[math]` `[quant]` | one research head each | `av aero`, `av physics`, `av math`, `av quant` |

Every command fails cleanly with an install hint when its extra is missing.

## The registry (Docker)

```bash
docker pull ghcr.io/leon1706-lol/aether-vault-engine:latest
docker pull 12leon/aether-vault-engine:latest          # the same image on Docker Hub
```

`av init` detects Docker and walks you through the Local mode stack (registry, database, cache, dashboard). See
[Low-memory mode](low-memory.md) for small machines.

## From source

```bash
git clone https://github.com/leon1706-lol/Aether-Vault
cd Aether-Vault
pip install -e .[dev]
```

## Accounts, the cloud and the desktop app

Nothing on this page needs an account. Accounts, plans and cloud sync are optional: [Accounts](../guide/accounts.md),
[Cloud sync](../guide/cloud-sync.md) and the [Desktop app](../guide/desktop-app.md).

## Verify an install

```bash
av doctor            # repo and environment checks
av doctor --resources
```
