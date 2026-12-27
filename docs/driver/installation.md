# Installation

| Command | What you get |
|---|---|
| `pip install aether-vault` | AV Lite, AV Main and AV Driver (inactive) |
| `pip install "aether-vault-lite[driver]"` | AV Lite and AV Driver |
| `pip install aether-vault-lite` | AV Lite only; `av driver status` says "Not installed" |
| `pip install "aether-vault[all]"` | Everything, including the compute and container extras |

```bash
av driver install                # the Python parts (already there after the commands above)
av driver install --filesystem   # the operating system's filesystem driver (asks first, needs administrator rights)
av driver enable                 # core, io, security, cache, data
av driver enable fs              # mounting
av driver doctor                 # says what is missing and what to do
```

| System | Filesystem driver | Install |
|---|---|---|
| Windows | [Dokany](https://github.com/dokan-dev/dokany) (LGPL), or the built-in Projected File System (read-only) | `winget install dokan-dev.Dokany` |
| Linux | fuse3 | your distribution's `fuse3` package |
| macOS | macFUSE or FUSE-T (**preview**, see [platform adapters](development/platform-adapters.md)) | from their websites |

`av driver uninstall` removes the Driver's settings and state; `--purge-cache` also its cache. Your repositories are never
touched. Going back from Main to Lite keeps the Driver installed.
