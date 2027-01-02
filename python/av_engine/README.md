# av_engine: the vault on this computer

Everything the command line and the SDK do to a repository happens here: the index, refs, object store, staging, commit,
restore, the offline queue, the registry client and the sign-ins.

Rule: imports only `av_core` (and third-party packages). The 1.16 `av_cli.<module>` names of the moved modules are listed
in `av_core/moved.py` and import the same module objects.

Example: `from av_engine import refs; refs.current_branch(repo_root)`.

| Module | Holds |
|---|---|
| `repo.py`, `ignore.py`, `threads.py` | Finding the repository and its config, the ignore rules, thread counts |
| `staging.py`, `objects.py`, `index.py`, `objstore.py`, `casobj.py` | Hashing into the store, reading it back, the index |
| `commitpath.py`, `treecommit.py`, `importhistory.py` | `commit_staged()`, the one commit writer |
| `materialize.py`, `worktree.py`, `mergeflow.py` | `_materialize_tree()`, the one restore path |
| `pending.py`, `sync.py`, `client.py`, `client_objects.py` | The offline queue and the registry |

## Design rules

- **Canonical hashing**: `hash_file_safe` always produces plain SHA-256; layer and chunk shards are extra objects.
- **One restore path**: checkout, clone, pull and merge all go through `_materialize_tree()`.
- **One commit writer**: CLI, SDK, watch and plugins all go through `commit_staged()` -> `_finalize_commit()`.
- **Offline resilience is sacred**: an unreachable or refusing registry queues in `.av/pending_push`; nothing is lost.

