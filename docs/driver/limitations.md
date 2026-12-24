# Limitations

- macOS mounts are a preview; AMD graphics cards are untested; the Windows filter driver is not released.
- The kernel module is for Linux only, and there is no macOS kernel part.
- ProjFS mounts are read-only and keep opened files as copies until unmount.
- Agent rules do not stop a program of your own user from opening a mounted folder.
- Commits made before block checksums download a whole piece before its first byte.
- Data folders have no version history, and two writers of one file get a conflict copy.
- A restarted Kubernetes node plugin remakes its mounts.
- The proofs cover decision rules, not drivers, operating system calls or thread timing.
- zstd data is decompressed on the processor, not on the graphics card.
- No performance claim is made without a recorded benchmark.

## macOS (preview)

With FUSE-T a mounted folder can stay behind when the Driver's process is killed, and file names with accents are listed
in their decomposed Unicode form. `av fs unmount` or `umount` removes such a folder.
