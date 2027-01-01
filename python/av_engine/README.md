# av_engine: the vault on this computer

Everything the command line and the SDK do to a repository happens here: the index, refs, object store, staging, commit,
restore, the offline queue, the registry client and the sign-ins.

Rule: imports only `av_core` (and third-party packages). The old `av_cli.<module>` names of the moved modules are aliases
of the same module objects.

Example: `from av_engine import refs; refs.current_branch(repo_root)`.
