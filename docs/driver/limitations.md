# Limitations

- macOS mounts are tested in CI only, never on a desk Mac; AMD loading has only run on the built-in Radeon of one Ryzen processor, never on an add-in card; the Windows filter driver is not released.
- The kernel module is for Linux only. There is no macOS kernel part, since Apple is phasing out kernel extensions; macFUSE and FUSE-T can mount through FSKit instead, which has not been tested here.
- A mounted folder sends no file-change notifications (`inotify`, `ReadDirectoryChangesW`); a mount never changes anyway,
  and a `refresh` replaces it.
- Previews, the search index and antivirus scans never make the Driver fetch ahead in files over 64 MiB.
- ProjFS mounts are read-only and keep opened files as copies until unmount.
- Agent rules do not stop a program of your own user from opening a mounted folder.
- FUSE passthrough needs `CAP_SYS_ADMIN`, so a desktop user's Linux mounts do not use it, and it covers only files stored
  as one piece. The optional kernel module is the other way to disk speed.
- The compiled read path answers reads of already verified bytes on read-only mounts. Editable mounts, `strict` mounts,
  `verify=always` and every first read of a piece go through Python.
- Branch names are flat, as everywhere in `av`: `training-run-7`, not `training/run-7`.
- On Windows the virus scanner checks every new cache file when it is first opened, so the first read through a new mount,
  and the first read of data kept as many small pieces, is slower than later ones (measured: 690 MB/s against 1,800). Whoever
  wants that faster can exclude the Driver's cache folder from real-time scanning; that lowers the protection of that folder,
  needs an administrator, and is your choice. The Driver never changes scanner settings.
- Commits made without block checksums (before 1.14, or with them switched off) download a whole piece before its first byte.
- Data folders have no version history, and two writers of one file get a conflict copy.
- A restarted Kubernetes node plugin remakes its mounts.
- The proofs cover decision rules, not drivers, operating system calls or thread timing.
- zstd data is decompressed on the processor, not on the graphics card: NVIDIA's terms for nvCOMP were not cleared, so it is
  not used (see `LICENSING.md`).
- Not yet tried on a mount: the windows of Notepad, VS Code, image and video viewers, and Windows Search.
- On Windows, the first mount of a version with 100,000 files takes about 1.2 seconds; later mounts of the same commit take
  about 0.05 seconds from its saved index.
- No performance claim is made without a recorded benchmark.

## macOS (tested in CI)

With FUSE-T a mounted folder can stay behind when the Driver's process is killed, and file names with accents are listed
in their decomposed Unicode form. `av fs unmount` or `umount` removes such a folder.
