# Windows adapters

Dokany is the default. `--adapter projfs` uses the built-in Projected File System: no third-party driver, read-only, opened
files stay on disk as real copies until unmount. Turning the Windows feature on needs an administrator. The optional
[filter driver](windows-kernel-driver.md) is not released.

## Which one to choose

| | Dokany | ProjFS |
|---|---|---|
| Large files read in a row | slower | close to a local file |
| Disk used by opened files | only the cache | the cache and a real copy until unmount |
| Writing (overlay, write-back), drive letters | yes | no |

Measured numbers are in `development/BENCHMARKS-driver.md`. Choose ProjFS for read-only jobs that read large files again and
again and have the disk space; keep Dokany otherwise.
