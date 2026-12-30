# AV Lite commands

Run `av help NAME` for the options of one command. The [full reference](../reference/cli.md) marks each command with
its edition.

| Command | What it does |
|---|---|
| `av account` | Accounts on this computer. |
| `av add` | Add files (or directories) to the staging index. |
| `av auth` | Manage the optional access-token gate ("Protected" mode). |
| `av billing` | Subscription, users and storage limit. |
| `av branch` | List branches, create one, `-d NAME` to delete one, or `delete NAME --remote`. |
| `av bridge` | Keep using Git LFS, DVC or MLflow, with the files stored in AV. |
| `av capabilities` | Show what can be used here, in four layers: installed software, repository, remote... |
| `av checkout` | Checkout a branch or a specific commit hash. |
| `av clone` | Clone an existing project from a registry into a new directory. |
| `av cloud` | Cloud sync for this repository. |
| `av commit` | Record staged changes to the repository with optional tags and metrics. |
| `av completion` | Print the tab-completion script for SHELL (e.g. |
| `av config` | Set the LFS threshold in MB, the remote registry URL, the project name and/or object... |
| `av connection` | Sign-ins to other systems. |
| `av daemon` | Manage the optional `av` background daemon (opt-in; off by default). |
| `av diff` | Compare two commits: `av diff` (HEAD with its parent), `av diff B` (B with its parent),... |
| `av doctor` | Diagnose common repo and environment problems. |
| `av driver` | Optional AV Driver: open any version as a folder. |
| `av edition` | Show which edition is in effect (AV Lite or AV Main), or switch it. |
| `av fetch` | Download the objects one or more tracked paths need at HEAD into `.av/objects`, without... |
| `av file` | Generate scaffold files (.avignore, .avattributes) in the repo root. |
| `av fs` | Mount a version of a repository as a folder (AV Driver). |
| `av fsck` | Verify local objects, commits, branches and tags. |
| `av gc` | Trigger garbage collection on the remote CAS server (or, with... |
| `av hardware` | What this machine can do, and the performance profile that suits it. |
| `av help` | Show help for COMMAND (and subcommand), or the command list. |
| `av import-lightning` | Bring in a Lightning checkpoint made before the plugin. |
| `av import-mlflow` | Bring in one MLflow run. |
| `av import-pytorch` | Bring in a PyTorch checkpoint made before. |
| `av import-transformers` | Bring in a Transformers checkpoint folder. |
| `av init` | Initialize a new Aether-Vault repository in the current directory. |
| `av list-meta` | Display all registered tag labels and metric keys for this repository. |
| `av log` | Show local commit history, newest first. |
| `av login` | Log in via SSO and store a session for this machine (`av logout` clears it). |
| `av logout` | Clear the locally stored SSO session (does not revoke it server-side -- use `av token... |
| `av ls-files` | List tracked files, or only those in one state (same classification as `av status`). |
| `av ls-tree` | List the files recorded in a commit's tree (branch, tag, HEAD~N or hash), optionally... |
| `av merge` | Merge another branch or commit into the current branch. |
| `av migrate` | Bring a project from another tool, or move one to a new machine. |
| `av plugin` | Search, install and check plugins. |
| `av pull` | Fetch the current branch from the registry and fast-forward onto it. |
| `av push` | Retry pushing locally committed but not-yet-synced commits (and tags) to the registry. |
| `av quiet` | Keep background work and memory use down. |
| `av reflog` | Show where HEAD (or a branch) has pointed, newest first: the way back after a reset. |
| `av remote` | Manage named registries (origin is the repo's own). |
| `av reset` | Move the current branch to REV. |
| `av restore` | Restore only PATHS (files or directories) from a commit. |
| `av revert` | Undo one commit by recording a NEW commit that inverts its changes (history is kept). |
| `av rm` | Stop tracking PATHS and delete them; the next commit records the deletion. |
| `av show` | Show a commit (branch, tag, HEAD~N or hash): header, metrics, signature, and what it... |
| `av stash` | Temporarily shelve uncommitted changes (staged + modified tracked files). |
| `av stats` | Numbers measured from this repository. |
| `av status` | Show the working tree status. |
| `av switch` | Switch to a branch, or create one with `-c`. |
| `av tag` | Create, list, show and delete tags. |
| `av trial` | The free Team trial. |
| `av unstage` | Unstage files staged by `av add`, without touching the working tree. |
| `av update` | Check for, and optionally install, the latest aether-vault release. |
| `av upgrade` | Check or apply the step from AV Lite to AV Main. |
| `av verify` | Verify COMMIT_HASH: an ed25519 commit signature when present, else a legacy HMAC... |
| `av whoami` | Show the identity the currently configured registry resolves you as. |

`billing`, `auth`, `diff`, `driver` and `migrate` have a few parts that need AV Main. See [limitations](limitations.md).

## For scripts and agents

Put `--output json` before the command. You get one JSON object with `ok`, `data` and `error`.

```bash
av --output json status
```

## The same from Python

```python
from av_sdk import Repo

with Repo.init("my-project") as repo:
    repo.add("model.bin")
    repo.commit("epoch 12", metrics={"val_loss": 0.031})
    print(repo.log(limit=5))
```

See the [Python SDK](../agents/sdk.md) for every method.
