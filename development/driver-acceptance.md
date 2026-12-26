# AV Driver: release acceptance

The fifteen areas of the Driver concept (section 17) and what proves each. Test paths are under `tests/driver/` unless
they start with another folder. "Partly" names what is not proven.

| Area | Proof | Result |
|---|---|---|
| Installation | CI `driver-install` (three systems, Lite and Main), `core/test_package.py`, `core/test_packaging.py` | Partly: macOS is a preview |
| Lite compatibility | `compatibility/test_lite_main_compat.py`, `core/test_cmd_fs.py`, `tests/lite/` | Passes on Windows and Linux |
| Main compatibility | `compatibility/test_lite_main_compat.py`, `core/test_company_rules.py`, `container/test_csi.py`, `scripts/csi_e2e.sh` | Passes |
| Checksum lists, old and new | Against the real 1.14 registry and client (2026-12-25): push, clone by both, fsck, old commits on top, old `gc --local` | Passes |
| Repository safety | `filesystem/test_overlay.py`, `core/test_overlay_commit_edges.py`, `writeback/test_kill.py`, `scripts/driver_soak.py` (ends with `av fsck`) | Passes |
| Snapshot consistency | `filesystem/test_conformance.py`, Lean `DriverPinned` | Passes |
| Integrity | `cache/test_ranged.py`, `cache/test_trace.py`, Lean `DriverServe`, `DriverBlocks`, `DriverFailClosed`, soak damage action | Passes |
| Filesystem semantics | `filesystem/test_conformance.py`, `test_windows_mount.py`, `test_linux_mount.py` | Passes on Linux and Windows |
| Cache | `cache/test_store.py`, `cache/test_concurrency.py`, `core/test_isolation.py`, `security/test_two_users.py` | Passes on Windows and Linux; a second Linux user is refused |
| I/O bounds | `io/test_engine_property.py`, Lean `DriverScheduler` | Passes |
| Remote access | `io/test_transfers_aio.py`, `lake/test_http.py` | Passes against the fault server |
| Security | One file per threat in `security/` (paths, links, traversal, hostile metadata, expired rights, cache isolation, two users, mount races, interrupted writes, corrupt objects, IPC, privileges, damaged state), `core/test_access.py`, fuzz targets in `fuzz/targets.py` | Passes on Windows and Linux; kernel paths are tested in test machines |
| Concurrency | `cache/test_concurrent_index.py`, `filesystem/test_manager.py`, Lean `DriverConcurrent` | Passes |
| Recovery | `lake/test_lake_kill.py`, `writeback/test_kill.py`, soak kill action, `filesystem/test_linux_mount.py` (the shutdown signal) | Partly: a real Windows logoff is not tested; it ends the runtime like the kill test does |
| Performance | `av driver benchmark`, `performance/test_benchmark.py`, `BENCHMARKS-driver.md` | Measured; the Windows mount goal of 50% of local speed is not reached |
| Cross-platform | CI `driver-linux`, `driver-windows`, `driver-arm`, `driver-macos` | Partly: macOS has not passed |
