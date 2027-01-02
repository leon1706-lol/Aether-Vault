# av_core: the base layer

What every other package shares and what has no dependency on AV itself.

| Module | Holds |
|---|---|
| `codec.py` | `avz1`, the compressed form of stored objects |
| `canonical.py` | The one canonical form of a stored document (its bytes, id and what is signed) |
| `signing.py` | Ed25519 signing and verification of commits and documents |
| `relpath.py`, `refnames.py` | What a safe path and a valid ref name are, the same for client and registry |
| `hashing.py` | The SHA-256 of a file, through the C++ core when it is installed |
| `outputmode.py` | Whether a command writes text or JSON |
| `errors.py`, `area.py`, `operations.py` | Exit codes and errors; the types an area is declared with; the one way an operation runs |
| `moved.py` | The 1.16 names of moved modules, and the import hook that serves them |
| `lean.py` | The environment the Lean toolchain runs in |
| `netaddress.py` | Which addresses are public |
| `audit_chain.py` | The hash chain of the audit log |
| `sealing.py` | Encrypted files and signed manifests of backups |

Rule: nothing here imports `av_cli`, `av_server`, `av_sdk` or another AV package (`tests/test_structure.py`).
Example: `from av_core.canonical import object_id; object_id({"kind": "plan"})`.
