# Windows adapters

Dokany is the default. `--adapter projfs` uses the built-in Projected File System: no third-party driver, read-only, opened
files stay on disk as real copies until unmount. Turning the Windows feature on needs an administrator. The optional
[filter driver](windows-kernel-driver.md) is not released.
