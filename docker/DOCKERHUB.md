# Aether-Vault engine

High-performance artifact version control for ML models and datasets: content-addressed, chunked and deduplicated, with semantic diffs,
runs and lineage, policy-gated promotion and a JSON/SDK surface built for autonomous training loops. This image is the registry (FastAPI)
and the dashboard (Next.js) in one container.

```bash
docker pull 12leon/aether-vault-engine:latest     # also on ghcr.io/leon1706-lol/aether-vault-engine
docker run -p 8000:8000 -p 3000:3000 -v av-data:/data 12leon/aether-vault-engine:latest
```

| Tag | What |
|---|---|
| `latest`, `vX.Y.Z` | the engine (registry + dashboard); multi-arch amd64/arm64 |
| `server-latest`, `server-vX.Y.Z` | the registry only |
| `webui-latest`, `webui-vX.Y.Z` | the dashboard only |
| `edge`, `server-edge`, `webui-edge` | the latest `master` build |

`AV_ENGINE_ROLE=server|webui|all` picks the role of the engine image. The CLI is `pip install aether-vault`; start a registry and a repo
with `av init`. Images are scanned before they are pushed and carry an SBOM and build provenance (verify with `gh attestation verify`).

Source, docs and license (PolyForm Noncommercial 1.0.0): <https://github.com/leon1706-lol/Aether-Vault>, <https://leon1706-lol.github.io/Aether-Vault/>.
