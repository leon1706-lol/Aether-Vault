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
