# What AV Lite leaves out

AV Lite and AV Main share one engine. The difference is what is installed.

| You need | Edition |
|---|---|
| Local versioning, restore and integrity | AV Lite |
| Push, pull, fetch and clone | AV Lite |
| Your own registry server and web dashboard | AV Main |
| Research tools for arrays, physics, math and finance | AV Main |
| Runs, sweeps, policies and promotion | AV Main |
| Framework plugins | AV Main |
| Users, roles, single sign-on and audit | AV Main |
| Migration from other tools and source plugins | AV Lite |
| Migration of a whole organisation, legal hold | AV Main |

A command from AV Main stops with exit code 27 and tells you how to install it.

## Parts of shared commands

| Command | Needs AV Main |
|---|---|
| `av auth` | `add-user`, `list-users`, `remove-user`, `rotate` |
| `av billing` | `program`, `referral`, `service`, `users` |
| `av diff` | `--content` |
| `av gc` | `(no flag: remote registry garbage collection)` |
| `av driver` | `kubernetes`, `policy`, `workload` |
| `av fs` | `mount --profile-name` |
| `av migrate` | `export`, `import` (moving to a new machine), `org`, `worker` |

## Compatibility

A repository opens in both editions. AV Lite keeps what AV Main wrote and never deletes it.

| Stored | What it is | Used by |
|---|---|---|
| `.av/HEAD` | Current branch | AV Lite and AV Main |
| `.av/refs` | Branches | AV Lite and AV Main |
| `.av/objects` | Content-addressed objects | AV Lite and AV Main |
| `.av/commits` | Commits and their metrics | AV Lite and AV Main |
| `.av/index` | Staging index | AV Lite and AV Main |
| `.av/config` | Repository configuration and remotes | AV Lite and AV Main |
| `.av/tags` | Tags | AV Lite and AV Main |
| `.av/registry.json` | Tag and metric registry | AV Lite and AV Main |
| `.av/stash` | Stashes | AV Lite and AV Main |
| `.av/logs` | Reflog | AV Lite and AV Main |
| `.av/pending_push` | Offline push queue | AV Lite and AV Main |
| `.av/pending_tags` | Offline tag queue | AV Lite and AV Main |
| `.av/journal` | Commit journal | AV Lite and AV Main |
| `.av/last_conflict.json` | Merge conflict state | AV Lite and AV Main |
| `.av/merge_state.json` | Merge in progress | AV Lite and AV Main |
| `.av/keys` | Commit signing keys | AV Lite and AV Main |
| `.av/trusted_keys` | Trusted signing keys | AV Lite and AV Main |
| `.av/repl_history` | Interactive session history | AV Lite and AV Main |
| `.av/lock` | Writer lock | AV Lite and AV Main |
| `.av/queue.lock` | Push queue lock | AV Lite and AV Main |
| `.av/actions.jsonl` | Agent action log | AV Lite and AV Main |
| `.av/attestations.log` | Attestations | AV Main (AV Lite keeps it) |
| `.av/branch_policy.json` | Branch policies | AV Main (AV Lite keeps it) |
| `.av/policies.json` | Promotion policies | AV Main (AV Lite keeps it) |
| `.av/canaries.json` | Canaries | AV Main (AV Lite keeps it) |
| `.av/context` | Context notes | AV Main (AV Lite keeps it) |
| `.av/env_snapshot.json` | Environment snapshot | AV Main (AV Lite keeps it) |
| `.av/improver` | Improver state | AV Main (AV Lite keeps it) |
| `.av/improver_policy.json` | Improver policy | AV Main (AV Lite keeps it) |
| `.av/repro` | Reproducibility captures | AV Main (AV Lite keeps it) |
| `.av/replay-venv` | Replay environments | AV Main (AV Lite keeps it) |
| `.av/run.json` | Active run | AV Main (AV Lite keeps it) |
| `.av/sandbox` | Sandbox jobs | AV Main (AV Lite keeps it) |
| `.av/sweeps` | Sweeps | AV Main (AV Lite keeps it) |
| `.av/tool_manifests` | Tool manifests | AV Main (AV Lite keeps it) |

## Repositories from a newer version

If a newer `av` wrote a format that yours does not know, commands that only read still work. Commands that write stop
with exit code 25 before they touch anything. Update `av` with `av update`.

## AV Driver on Lite

The Driver works on Lite. Kubernetes volumes and company mount rules need AV Main. Driver limits are listed
[here](../driver/limitations.md).
