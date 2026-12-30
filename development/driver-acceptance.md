# AV Driver: release acceptance

The fifteen areas of the Driver concept (section 17) and what proves each. Test paths are under `tests/driver/` unless
they start with another folder. "Partly" names what is not proven.

| Area | Proof | Result |
|---|---|---|
| Installation | CI `driver-linux-extra`, `macos-install` and `windows-install` (Lite and Main), `core/test_package.py`, `core/test_packaging.py` | Passes on three systems; macOS has run only in CI, not on a desk Mac |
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
| Recovery | a kill test for every named stop point (`test*kill*.py`, held to it by `core/test_fault_points.py`), soak kill action (2026-12-27 on Windows, 30 minutes each: Dokany 129 kills, ProjFS 268, every recorded step replayed against the models), `filesystem/test_linux_mount.py` (the shutdown signal) | Partly: a real Windows logoff is not tested; it ends the runtime like the kill test does |
| Performance | `av driver benchmark`, `performance/test_benchmark.py`, `BENCHMARKS-driver.md` | Measured; the Windows mount goal of 50% of local speed is not reached |
| Cross-platform | CI `driver-linux`, `driver-windows`, `driver-arm`, `driver-macos` | Passes on Linux, Windows and macOS (FUSE-T in CI: 252 tests passed, 23 skipped). The macOS job is required since 1.16 |

## Long soaks, 2026-12-28 and 2026-12-29

| Soak | Ran for | Result |
|---|---|---|
| Linux FUSE, container | 8 h | Passed |
| Windows Dokany, run 1 | 5 h 38 min | No Driver failure; the soak script itself stopped on a race with the watchdog, since fixed |
| Windows Dokany, run 2 | 1 h 55 min | No failure; ended by the stop below |
| Windows ProjFS | 4 h 38 min | No failure; ended by the stop below |

**The 8-hour soak on Windows is not passed.** At 01:07 on 2026-12-29, with Dokany run 2 and the ProjFS soak running side by
side, Windows stopped with bug check `0x0000000A`. The dump was not analysed, so the cause is unknown: neither the Driver's
load nor `dokan2.sys` 2.3.1 nor another driver is ruled out. The Windows soaks are not repeated on this computer until it is.

**Passed on 2026-12-30, in a virtual machine** (Windows, `av-test`, one adapter after the other), 8 hours each, exit 0, no
traceback or failed check:

| Soak | Ran for | Actions |
|---|---|---|
| Windows Dokany | 8 h | 8,438 commits, 16,849 edits, 25,064 reads, 4,248 forced kills, 4,206 damaged objects |
| Windows ProjFS (read-only) | 8 h | 14,547 reads, 3,793 forced kills, 3,738 damaged objects, 1 read refused |

A first Dokany attempt stopped after 2 h 23 min without an error when Windows Update restarted the machine; updates were then
switched off in the machine and the run started again. A virtual machine is not this computer's hardware, and the Linux soak
above ran the day before, not at the same time.

## Hardware and libraries that cannot be fully tried (1.1.0)

| Item | Tried on | Result |
|---|---|---|
| Decompression on the card (nvCOMP, `driver-nvidia`) | Not built | NVIDIA's terms were not cleared (`LICENSING.md`); zstd is decompressed on the processor |
| Direct storage, NVIDIA (cuFile through `kvikio`) | RTX 5080, Linux container under WSL2 | Compatibility mode only: 15,232 MB/s against 11,381 warm, 1,806 against 2,117 cold (`BENCHMARKS-driver.md`); true GPUDirect Storage not tried |
| Direct storage and kernels, AMD (`hipfile`, hipRTC) | No AMD add-in card | Tests that need no card pass; not tried on a card |
| Apple MPS | CI `driver-macos`, `accel/test_live_mps.py` | The runner offered the device and the loading test passed on 2026-12-28; a Mac on a desk was not tried |
| Intel XPU | No Intel card | Preview, not tried |
| A Mac on a desk | None available | CI only |
| Sharing between two computers: peer pairing and cache fabric | PC and VM (`av-test`) over the virtual switch, 600 MB, 2026-12-30; not two PCs | Pass after two fixes (Probleme #420, #421). Ending the sharing program or unplugging the network for 20 s mid-transfer: the missed pieces arrived on retry, the file's hash matched, no partial files left |
| Windows filter driver, redirected opens | `av-test`, Driver Verifier, 2026-12-30: `vm_test.py`, `vm_link_test.py` | Pass. Hard link, symbolic link, junction and mount point in place of a copy are refused since this run. `vm_soak.py 2` under Driver Verifier passed (over 9,000 cycles, 1,300 kills, 900 unloads, 80 million reads, no wrong bytes). The driver stays unreleased (no certificate) |

## Driver screen (desktop app and web UI), 2026-12-28

Checked against a fake desktop bridge in Chromium at 1280 and 390 px (`webui/e2e/driver.spec.ts`,
`webui/src/app/__tests__/driver*.test.tsx`). The app has one theme (dark); there is no light theme to check.

| Panel | Loading | Empty | Error | Filled | Keyboard |
|---|---|---|---|---|---|
| State (switch, modules, limits, running core, mount indexes) | Controls disabled until read | Not installed: one button | Message and retry | Checked | Switch and prompt, by keyboard |
| Mounted versions | Buttons disabled while running | "Nothing is mounted" | Message under the action | Checked | Native buttons and fields |
| Agents, models, computers, fabric, repair, jobs | Read only when asked; buttons disabled | Says nothing is there | Message under the action | Unit tests | Native buttons and fields |
| Cache, hardware, health, learned loading, more | Read only when asked | Says nothing is there | Message under the action | Unit tests | Native buttons and fields |

## Applications on a real Windows mount, 2026-12-28

Driven through the Windows shell on this PC, on Dokany and on ProjFS, with a text file, a PNG and a short AVI.

| Check | Dokany | ProjFS |
|---|---|---|
| Explorer lists the folders | Pass | Pass |
| Explorer copy out of the mount, hashes compared | Pass (3 of 3) | Pass (3 of 3) |
| Properties (size, dimensions, duration) | Pass | Pass |
| Thumbnails of the image and the video | Pass | Pass |
| An image decoder opens the file; text search over the folder | Pass | Pass |
| Editor-style save (write beside, then swap) | Pass on an overlay | Read-only adapter |

On 2026-12-30 (1.1.0, overlay mount) an Explorer window listed the folders, Notepad showed a text file, Photos an image and the
Windows media player a video, each opened from the mount. VS Code was not found on this PC. Windows Search does not index
mounted folders. Not tried: sleep and wake, log off and on, reboot.

The game test (`python scripts/driver_game_check.py --minutes 10`, with a game running) was not run: the owner dropped it on
2026-12-30.

## Local install of the branch, 2026-12-30

Windows 11, the owner's PC. The registry database, its stored files and the code were backed up to another drive first.

| Check | Result |
|---|---|
| Lite, Main, Driver and plugin SDK wheels, `pip check` | 1.16.0, 1.16.0, 1.1.0, 1.0.0; no broken requirements |
| Desktop app (NSIS, silent install) | 1.16.0 |
| Engine image recreated with its volumes | healthy, 1.16.0; schema 0028 to 0030; 41 commits, 2 refs and 3,265 stored files unchanged |
| `av doctor`, `av driver doctor` | 1.16.0 and 1.1.0; native core |
| Both real projects mounted read-only, every file and piece hashed | 189 files and 1 file, no mismatch, nothing extra |

The first mount right after the install failed with "the AV Driver runtime did not start" (15 s limit) and worked on the next
try. Five cold starts and two starts after a reinstall took 0.6 to 0.7 s, so it was not reproduced; a first virus scan of the
new files is the likely cause, not shown.
