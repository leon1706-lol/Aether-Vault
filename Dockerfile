# ============================================================================
# Aether-Vault Engine — ONE image, ONE container running ALL subservices.
#
# Both runtimes ship in the final layer: Python 3.12 runs the FastAPI registry, Node 24
# serves the Next.js standalone dashboard; docker/engine-entrypoint.sh supervises both.
# AV_ENGINE_ROLE (all|server|webui) selects what one container runs; the HA compose
# overlay uses server/webui to scale them apart, everything else leaves it at `all`.
#
# Stage invariant: the runtime Python minor must match the py-builder's (a cp312 wheel
# is rejected by a 3.11 interpreter). Keep them in sync.
# ============================================================================

# Build-time metadata, threaded through to every final stage's OCI LABELs and into the
# wheel's own version (via SETUPTOOLS_SCM_PRETEND_VERSION), since `.dockerignore`
# excluding `.git/` would otherwise make setuptools-scm always fall back to
# "0.0.0.dev0". All three default to a clearly-fake value so a build that forgets to
# pass them fails obviously rather than silently looking like a real release.
ARG AV_VERSION=0.0.0.dev0+unknown
ARG VCS_REF=unknown
ARG BUILD_DATE=unknown

# ── Stage 1: py-builder — C++17 core + wheel (unchanged logic) ──────────────
FROM python:3.12-slim-bookworm@sha256:632b142d1919e68b62ff253ce73cec78dc0ea7ae7809f096f50e36311ac3d0b2 AS py-builder
ARG AV_VERSION
# setuptools-scm reads this in preference to deriving a version from VCS state, which
# always fails with no .git/ in the build context.
ENV SETUPTOOLS_SCM_PRETEND_VERSION=$AV_VERSION
RUN apt-get update && apt-get install -y build-essential cmake g++
COPY setup.py pyproject.toml /build/
COPY packaging /build/packaging
COPY requirements/ci/build.txt requirements/ci/engine.txt /build/requirements/ci/
COPY src /build/src
COPY python /build/python
WORKDIR /build
# Three wheels are built: aether-vault-lite (all code), aether-vault (AV Main: dependencies plus `av_main`) and aether-vault-driver (AV Driver, off until enabled).
# Every dependency comes from the hash-locked requirements/ci/engine.txt (`aether-vault[sso,saml,sign,s3,azure]`
# resolved for linux x86_64 / cp312), built here where build-essential + the xmlsec headers
# exist, so the runtime stage installs from local wheels with zero network access.
RUN apt-get install -y --no-install-recommends libxml2-dev libxmlsec1-dev pkg-config \
    && pip install --no-cache-dir --require-hashes -r requirements/ci/build.txt \
    && pip wheel --require-hashes --no-deps -r requirements/ci/engine.txt -w /wheels \
    && pip wheel --no-deps --no-build-isolation ./packaging/aether-vault-plugin-sdk -w /wheels \
    && pip wheel --no-deps --no-build-isolation . -w /wheels \
    && pip wheel --no-deps --no-build-isolation ./packaging/aether-vault -w /wheels \
    && pip wheel --no-deps --no-build-isolation ./packaging/aether-vault-driver -w /wheels

# ── Stage 1b: node-runtime — source of the `node` binary shipped in the engine stage ──
FROM node:24-bookworm-slim@sha256:57701ab7c5e907b8a28c043c4ae5dad66156fc2016bc05602f07d688cf2c0202 AS node-runtime

# ── Stage 2: web-builder — Next.js standalone output ────────────────────────
FROM node:24-bookworm-slim@sha256:57701ab7c5e907b8a28c043c4ae5dad66156fc2016bc05602f07d688cf2c0202 AS web-builder
WORKDIR /build/webui
COPY webui/package.json webui/package-lock.json ./
RUN npm ci
COPY webui ./
ENV NEXT_TELEMETRY_DISABLED=1 \
    NEXT_PUBLIC_API_URL=http://localhost:8000
RUN npm run build

# ── Runtime: BOTH runtimes, one image ───────────────────────────────────────
# Named so every caller can pin `--target engine` explicitly: Docker builds the last stage
# when no target is given, which would silently change if a stage were ever appended.
FROM python:3.12-slim-bookworm@sha256:632b142d1919e68b62ff253ce73cec78dc0ea7ae7809f096f50e36311ac3d0b2 AS engine
# ARGs declared before the first FROM (top of file) do NOT automatically carry into any
# stage -- each stage that wants one must re-declare it (Docker's own scoping rule).
ARG AV_VERSION
ARG VCS_REF
ARG BUILD_DATE
LABEL org.opencontainers.image.title="aether-vault-engine" \
      org.opencontainers.image.description="Aether-Vault registry (FastAPI) + webui (Next.js) in one container" \
      org.opencontainers.image.version="$AV_VERSION" \
      org.opencontainers.image.revision="$VCS_REF" \
      org.opencontainers.image.created="$BUILD_DATE" \
      org.opencontainers.image.source="https://github.com/leon1706-lol/Aether-Vault" \
      org.opencontainers.image.licenses="PolyForm-Noncommercial-1.0.0"
# procps (pkill/ps/etc.) is NOT in python:3.12-slim by default — needed both for
# `docker exec <container> pkill ...` in e2e-engine-smoke's CI check and for real
# operational debugging.
# git and git-lfs are what the migration worker reads Git sources with.
# `apt-get upgrade` picks up Debian security-repo patches to packages already baked into
# the base image (e.g. libpcre2-8-0's CVE-2026-86145/89161, HIGH — the base tag itself
# isn't rebuilt often enough to always carry these) — every apt-get RUN in this file that
# produces a shipped image does this, not just at initial install time.
RUN apt-get update && apt-get upgrade -y \
    && apt-get install -y --no-install-recommends curl ca-certificates procps libxml2 libxmlsec1-openssl git git-lfs \
    && rm -rf /var/lib/apt/lists/*

# The Node runtime comes from the digest-pinned node image, not a piped install script: only the
# `node` binary is copied, so npm (and its vendored dependencies) never reaches the image.
COPY --from=node-runtime /usr/local/bin/node /usr/local/bin/node

COPY --from=py-builder /wheels /wheels
# Installs the whole dependency closure from the local wheels py-builder built, no network.
RUN pip install --no-cache-dir --no-index /wheels/*.whl \
    && groupadd --gid 10001 av \
    && useradd --uid 10001 --gid av --no-create-home --home-dir /tmp --shell /usr/sbin/nologin av \
    && mkdir -p /data && chown av:av /data && chmod 750 /data

# Next standalone bundle: server.js at /webui/server.js, static assets beside it.
COPY --from=web-builder /build/webui/.next/standalone /webui
COPY --from=web-builder /build/webui/.next/static /webui/.next/static
COPY --from=web-builder /build/webui/public /webui/public

COPY docker/engine-entrypoint.sh /engine-entrypoint.sh
COPY docker/engine-healthcheck.sh /engine-healthcheck.sh
RUN chmod +x /engine-entrypoint.sh /engine-healthcheck.sh

ENV AV_DATA_DIR=/data \
    HOME=/tmp \
    WEBUI_PORT=3000 \
    HOSTNAME=0.0.0.0 \
    NODE_ENV=production
EXPOSE 8000 3000
# Unprivileged from here on. /data (a named volume or a mount owned by uid 10001) and /tmp are the only
# writable paths, so the image also runs with `--read-only --tmpfs /tmp`.
USER 10001:10001
# Baking the same dual python-urllib(/api/ready) + node-fetch(:3000/) probe
# docker-compose.yml runs into the image means a bare `docker run` still gets a real
# health signal. `/api/ready`, not `/api/health`: a container whose DB/Redis/data-dir
# isn't usable yet should show unhealthy, not just "the process is alive".
# /engine-healthcheck.sh probes over bash's /dev/tcp -- no python/node process forked per
# tick; role-aware, and 30 s not 10 s.
HEALTHCHECK --interval=30s --timeout=10s --start-period=40s --retries=5 \
  CMD /engine-healthcheck.sh
ENTRYPOINT ["/engine-entrypoint.sh"]
