# docker

Owns the runtime assets of the consolidated Aether-Vault ENGINE image: ONE image, ONE
container running all subservices.

- `engine-entrypoint.sh` - container entrypoint/supervisor. Dispatches on
  `AV_ENGINE_ROLE`: `all` (default) runs the uvicorn registry (:8000) AND the Next.js
  standalone server (:3000). A dead subservice is restarted INDEPENDENTLY
  (`record_restart`'s sliding-window budget,
  `AV_ENGINE_MAX_RESTARTS`/`AV_ENGINE_RESTART_WINDOW_SECS`, default 5 restarts/300s); only
  exceeding that budget (or `AV_ENGINE_RESTART_SUBSERVICE=0`) shuts the whole container
  down, at which point `restart: unless-stopped` brings the whole engine back. `server` /
  `webui` run one subservice each (used by the HA overlay).

The multi-stage Dockerfile lives at the repo root; compose files are
`../docker-compose.yml` (dev, build-based) and
`../python/av_cli/docker/docker-compose.release.yml` (pulls GHCR images). Healthchecks
use what the image already ships - python-urllib for :8000, node fetch for :3000 - no
extra packages installed for healthchecking.

## Build target

One image, one target: `engine` (what `docker-compose.yml` builds and what `release.yml`/`docker-edge.yml` publish as
`aether-vault-engine:{latest,vX.Y.Z,edge}`). The Dockerfile used to carry slim `server`/`webui` targets; they and their tags were
removed in v1.10.0 (`VERSIONING.md`, "Removed in v1.10.0: one Docker image"). `AV_ENGINE_ROLE=server|webui` still runs one half
of the engine per container for the HA overlay.

Never build without an explicit `--target`/`target:` on a Dockerfile with more than one
runtime stage - Docker defaults to the LAST stage in the file, which silently changed
once when a new stage was appended after the original one (`development/Probleme.md`
has the incident). `docker-compose.yml`, `release.yml`, `docker-edge.yml`, and
`tests.yml`'s `e2e-engine-smoke` job all pin `target: engine`/`--target engine`
explicitly for exactly this reason.

Orchestrator liveness (`/api/health`) vs. readiness (`/api/ready`) probe stanzas live in
`development/infrastructure.md`.

## Edition

The engine image installs `aether-vault`, so it is AV Main.
