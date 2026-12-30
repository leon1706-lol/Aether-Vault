# AV Lite

AV Lite is the light way into Aether-Vault. It keeps versions of your models, datasets and code on your own computer.
You need no server, no account and no background service.

## Who it is for

- You train models and want to go back to an earlier checkpoint.
- You keep datasets that change over time.
- You work on a laptop or a lab machine that is often offline.
- You know Git, but Git struggles with your large files.
- You write scripts or agents that record their own results.

## Five words to know

| Word | What it means |
|---|---|
| Commit | A saved snapshot of your files, with a message and optional numbers. |
| Object | The stored content of a file or a part of it. The same content is stored once. |
| Checkpoint | A saved state of a model during or after training. |
| Layer | One named block of numbers inside a model file. AV Lite stores changed layers only. |
| Remote | A registry somewhere else that you can copy your commits to. It is optional. |

## What you can do

| Feature | In AV Lite |
|---|---|
| Version models, datasets and code | Yes |
| Store only what changed (layers and chunks) | Yes |
| History, branches, tags and merges | Yes |
| Compare two versions of an artifact | Yes |
| Restore one file or a whole snapshot | Yes |
| Integrity check, cleanup and storage figures | Yes |
| Work offline | Yes |
| Push, pull, fetch and clone with a remote | Yes |
| Python SDK and JSON output | Yes |

## What it leaves out

These parts belong to AV Main. See [limitations](limitations.md) for the full list.

- Running your own registry server and web dashboard.
- Research tools, runs, sweeps and promotion policies.
- Enterprise users, roles, single sign-on and audit.

## Not a trial

AV Lite has no time limit, no file limit and no size limit. It does not ask you to sign up. Your repository never
locks, and your history stays yours if you never install anything else.

## Next steps

- [Install AV Lite](installation.md)
- [Make your first repository](first-repository.md)

*The first-use design was checked with simulated users, not real people.*

## Bringing an existing project

`av migrate .` reads a project from Git, Git LFS, DVC, MLflow and [many other tools](../reference/migration-sources.md), shows a
plan, copies, and checks every file. The source is not changed. It is part of AV Lite and needs no server; see
[your first migration](../integrations/migrate.md).
