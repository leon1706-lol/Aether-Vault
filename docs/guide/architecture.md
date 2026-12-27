# Architecture

```mermaid
flowchart LR
  subgraph Client["Your machine"]
    CLI["av CLI / native launcher"]
    SDK["av_sdk.Repo"]
    PLG["Framework plugins<br/>(Lightning, Transformers, MLflow, PyTorch)"]
    DMN["Daemon<br/>(warm state, idempotent commits)"]
    CORE["Commit core<br/>commit_staged -> _finalize_commit"]
    STORE[".av/ objects, refs, commits<br/>pending_push queue"]
    CPP["C++ core<br/>SHA-256, CDC, safetensors"]
    WEB["Web UI / desktop app"]
  end
  subgraph Registry["Registry (one engine image)"]
    API["FastAPI server"]
    PG[("PostgreSQL<br/>row-level security")]
    RD[("Redis<br/>Bloom filter, replay cache,<br/>revocation channel")]
    CAS[("CAS objects")]
    HOOK["Webhooks<br/>signed, retried, dead-lettered"]
  end
  IDP["Identity provider<br/>OIDC / SAML / SCIM"]

  CLI --> DMN --> CORE
  CLI --> CORE
  SDK --> CORE
  PLG --> SDK
  CORE --> CPP
  CORE --> STORE
  STORE -- "av push (queues when offline)" --> API
  WEB --> API
  API --> PG
  API --> RD
  API --> CAS
  API --> HOOK
  IDP --> API
```

Every commit, from the CLI, the SDK, `watch` or a plugin, goes through one function (`commit_staged` then
`_finalize_commit`); every restore goes through one function (`_materialize_tree`). A network failure queues work in
`.av/pending_push` instead of losing it.

## The registry

One image, `aether-vault-engine`, runs the API (`AV_ENGINE_ROLE=server`), the web UI (`webui`) or both (`all`).
PostgreSQL holds commits, refs, runs, audit and identity with row-level security per tenant; Redis holds the Bloom
filter, SSO replay protection and the token-revocation channel that makes a revocation reach every replica at once;
objects are content-addressed files. See [Concepts](concepts.md) for the data model and
[Remotes and sync](remotes-and-sync.md) for the push and fetch protocol.


## See it on your machine

```bash
av doctor
av daemon status
av --output json status
```

## AV Driver

The Driver sits above the storage contract `av_sdk.storage` and adds no second storage engine. See [its architecture](../driver/architecture.md).
