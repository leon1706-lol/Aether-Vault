# Platform adapters

An adapter only translates its system's callbacks into `MountHost` calls; names, reads, hydration and errors are shared, and
one conformance suite runs on each (`tests/driver/filesystem/test_conformance.py`).

| Adapter | Writable | Notes |
|---|---|---|
| Dokany (Windows) | overlay | folders and drive letters |
| ProjFS (Windows) | no | opened files stay as real copies until unmount; new files cannot be refused, only reported |
| FUSE (Linux) | overlay | `nosuid,nodev` |
| macFUSE / FUSE-T (macOS) | overlay | **preview**: tried by a non-gating CI job, not on a developer's Mac |
| kernel (Linux) | no | needs the [optional module](../linux-kernel-module.md) |
