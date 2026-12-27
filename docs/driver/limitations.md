# Limitations

- macOS mounts are a preview; AMD loading has only run on the built-in Radeon of one Ryzen processor, never on an add-in card; the Windows filter driver is not released.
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
- On Windows the first read of a file through a new mount is slowed by the virus scanner opening each new cache file.
- Commits made before block checksums download a whole piece before its first byte.
- Data folders have no version history, and two writers of one file get a conflict copy.
- A restarted Kubernetes node plugin remakes its mounts.
- The proofs cover decision rules, not drivers, operating system calls or thread timing.
- zstd data is decompressed on the processor, not on the graphics card.
- Not yet tried on a mount: the windows of Notepad, VS Code, image and video viewers, and Windows Search.
- On Windows, mounting a version with 100,000 files takes about 1 to 1.3 seconds.
- No performance claim is made without a recorded benchmark.

## macOS (preview)

With FUSE-T a mounted folder can stay behind when the Driver's process is killed, and file names with accents are listed
in their decomposed Unicode form. `av fs unmount` or `umount` removes such a folder.
