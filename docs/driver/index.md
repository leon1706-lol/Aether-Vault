# AV Driver

**Your vault, as a folder.** AV Driver is the optional system layer of Aether-Vault: it shows a version of a repository as an
ordinary folder, downloads only what is read, keeps a verified cache, and loads models into graphics memory. It works with
AV Lite and with AV Main.

```bash
av driver enable fs
av fs mount ./model --repo . --ref main     # programs read ./model like any folder
av fs unmount ./model
```

- **Optional.** Installed never means running: nothing starts until you enable it, and `av driver off` stops everything.
- **Same data.** No second storage engine and no second repository format. A mount shows exactly one commit and never changes.
- **Verified.** No byte is served before its hash matched what the commit recorded.

Start with [installation](installation.md) and [mounts](filesystem/mounts.md). What it cannot do is listed in
[limitations](limitations.md). No speed claim is made here; recorded measurements are in [performance](io/performance.md).
