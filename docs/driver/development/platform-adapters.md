# Platform adapters

An adapter only translates its system's callbacks into `MountHost` calls; names, reads, hydration and errors are shared, and
one conformance suite runs on each (`tests/driver/filesystem/test_conformance.py`). Where a host has a compiled file
table, the Dokany, FUSE and ProjFS adapters hand their callbacks to `av_driver._core` (`native/src/core/adapter_*.cpp`);
exceptions never cross a callback.

| Adapter | Writable | Notes |
|---|---|---|
| Dokany (Windows) | overlay | folders and drive letters |
| ProjFS (Windows) | no | opened files stay as real copies until unmount; new files cannot be refused, only reported |
| FUSE (Linux) | overlay | `nosuid,nodev` |
| macFUSE / FUSE-T (macOS) | overlay | tried by a required CI job, never on a desk Mac |
| kernel (Linux) | no | needs the [optional module](../linux-kernel-module.md) |
