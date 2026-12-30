# Install

## Choose an edition

```bash
pip install aether-vault-lite        # AV Lite: local versioning, no server
pip install aether-vault             # AV Lite and AV Main: registry, research tools, enterprise
pip install "aether-vault[all]"      # everything, with all integrations
av --version
av edition
```

See [AV Lite](../lite/index.md) and the [edition reference](../reference/editions.md). Upgrading from 1.13 or older:
run `pip uninstall -y aether-vault` once first. If `av` stopped working, run
`pip install --force-reinstall --no-deps aether-vault-lite`.

Python 3.10 or newer. Prebuilt wheels carry the C++ core; without one for your platform, pip builds it from source and needs a
C++ toolchain and CMake.

## Extras (on `aether-vault`)

| Extra | Adds | For |
|---|---|---|
| `[main]` | nothing: the same as plain `aether-vault` | scripts that want to say it |
| `[all]` | every integration below, plus SSO and cloud storage | one install with everything |
| `[dev]` | pytest, hypothesis, ruff, mypy, build tools | developing Aether-Vault itself |
| `[sign]` | nothing: signing is included in both editions | older install commands |
| `[watch]` | `watchdog` | event-driven `av watch` |
| `[sci]` | numpy, h5py, scipy, pyarrow, meshio, astropy, pint | `av inspect`, `av units`, `av diff --content` |
| `[aero]` `[physics]` `[math]` `[quant]` | one research head each | `av aero`, `av physics`, `av math`, `av quant` |

Every command fails cleanly with an install hint when its extra is missing.

## The registry (Docker)

The registry is part of AV Main.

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

## Keep it up to date

`av update` checks for a newer release and installs it. To have that happen by itself:

```bash
av update --enable-auto-update      # off again with --disable-auto-update
```

One switch covers three things. At most every six hours a background process upgrades `av`, then moves a running local
engine to the matching release after dumping its database to `~/.aether-vault/backups/`; what it did is in
`~/.aether-vault/auto-update.log`. The desktop app installs its own updates at start-up without asking (**Help > Update
automatically** is the same switch).

## Verify an install

```bash
av doctor            # repo and environment checks
av doctor --resources
```

## AV Driver

`pip install aether-vault` also installs AV Driver, inactive until `av driver enable`. On Lite use
`pip install "aether-vault-lite[driver]"`. See [Driver installation](../driver/installation.md).

## Coming from another tool

`pip install "aether-vault-lite[migration]"` adds every migration source's library. A single one can be installed with its own
extra, such as `[migrate-huggingface]`. Then run `av migrate .` in your project ([guide](../integrations/migrate.md)).
