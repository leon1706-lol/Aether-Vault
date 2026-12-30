# Architecture

```
apps, ML frameworks, containers
   | files                | Python, C API, av:// addresses
 mount (Dokany, ProjFS, FUSE)    av_driver API
             |                        |
      one runtime process per user: scheduler, cache, security, modules
                          |
              av_sdk.storage (the only import allowed)
                          |
     av: object store, client, references, the single commit writer
```

The runtime starts when something needs it and ends after five minutes with nothing mounted. Every decision rule is a pure
function in `av_driver/rules/`, modelled and proven in Lean 4 (`formal/AetherVaultFormal/Driver*.lean`) and compared with the
Python on thousands of generated cases. The proofs cover the decision logic, not operating system calls, kernel drivers or
thread timing; those are tested.

## Compiled core

`av_driver._core` (C++17) serves a mounted folder without the Python interpreter: the Dokany, FUSE and ProjFS callbacks,
open file handles, read planning and serving, and the file tree from the mount index. It calls back into Python only for
a piece that is not in the cache, an access decision, a provenance file, a write and shutdown.

Transfers, verification of downloads, the cache database, commits, sign-in and settings stay in Python, because
measurements showed that C++ would not shorten them (`development/BENCHMARKS-driver.md`, "Measured and not used").

`AV_DRIVER_CORE` or the `core` setting picks `auto` (the default: the compiled core where it was built), `native` or
`python`. Without a compiler the package installs without it. Both cores give the same answers, which the tests check;
`av driver status` says which one runs and why. Mounts that rename, compare, write back to a branch or show an app's
folder layout are served by Python.
