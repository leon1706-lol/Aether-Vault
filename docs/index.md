# Aether-Vault

High-performance artifact version control for machine learning: models and datasets, content-addressed and chunked, with
semantic diffs, runs and lineage, policy-gated promotion, and a JSON/SDK surface built for autonomous training loops.

It comes in two editions that share one engine and one repository format: **AV Lite** (`pip install aether-vault-lite`) is the local-first edition, with versioning, deduplication, layer splitting, history, restore, integrity checks and a remote client, and needs no server, account or background service; **AV Main** (`pip install aether-vault`) adds the registry server, research tools, runs, policies and enterprise administration. A repository made with AV Lite opens in AV Main without conversion. **[AV Driver](driver/index.md)**, a core feature that installs with AV Main (`pip install "aether-vault-lite[driver]"` adds it to AV Lite), opens any version as an ordinary folder: only what a program reads is downloaded, and every byte is checked against the commit.

```bash
pip install aether-vault-lite
# or: pip install aether-vault             (Lite + Main)
av init                                    # local repository; no server needed with AV Lite
av add train.py model.safetensors
av commit -m "first commit" --metric val_loss=0.034
av push                                    # offline? it queues and drains later
```

## Where to go next

| You want to | Read |
|---|---|
| Start with the lightweight edition | [AV Lite](lite/index.md) |
| Install it, pick extras, run the registry | [Install](getting-started/install.md) |
| One continuous path from `init` to a handoff | [Your first repo](getting-started/first-repo.md) |
| Understand commits, layers, chunking and refs | [Concepts](guide/concepts.md) |
| Drive it from an agent | [For agents](agents/for-agents.md), [SDK](agents/sdk.md), [Contracts](agents/contracts.md) |
| Run a registry for a team | [Enterprise operator guide](operations/enterprise-operator-guide.md) |
| See what is proved and tested | [Testing](testing/testing.md), [Formal proofs](testing/formal.md) |
| Look something up | [CLI reference](reference/cli.md), [Exit codes](reference/exit-codes.md), [HTTP API](reference/http-api.md) |

## What is different

- **One engine, two editions.** AV Lite and AV Main differ in installed capabilities, never in the repositories they create.
- **Offline resilience is a contract.** A network failure queues work in `.av/pending_push`; it never loses it. `unreachable_queued`
  means safe, not an error.
- **One commit path, one restore path.** Every commit (CLI, SDK, `watch`, plugins) goes through a single writer; every working-tree
  write goes through a single restore function.
- **Contracts are versioned.** JSON envelopes, exit codes 10-27, `.avh` documents and HTTP payloads change additively with a MINOR bump.
- **The pure decision logic is machine-checked.** Lean 4 specs model the gates, merge, ignore rules, chunking and more; the real
  Python and C++ are run against them on every test run. See [Formal proofs](testing/formal.md).
