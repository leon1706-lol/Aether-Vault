#!/usr/bin/env bash
# Benchmarks only: a registry with an empty database, cache and data directory, so every capture starts equal
# (`gc` walks everything that was ever pushed). Usage: ci_fresh_registry.sh N
set -euo pipefail
n="$1"
pid="${RUNNER_TEMP}/registry.pid"
if [ -f "$pid" ]; then
  kill "$(cat "$pid")" 2>/dev/null || true
  while curl -sf http://localhost:8000/api/health >/dev/null; do sleep 1; done
fi
PGPASSWORD=av_password psql -q -h localhost -U av_user -d aether_vault_test -c "CREATE DATABASE bench_${n}"
export DATABASE_URL="postgresql+asyncpg://av_user:av_password@localhost:5432/bench_${n}"
export REDIS_URL="redis://localhost:6379/${n}"
export AV_DATA_DIR="${RUNNER_TEMP}/av-data-${n}"
nohup python -m uvicorn av_server.server:app --host 0.0.0.0 --port 8000 > "${RUNNER_TEMP}/registry-${n}.log" 2>&1 &
echo $! > "$pid"
for _ in $(seq 1 30); do
  curl -sf http://localhost:8000/api/health >/dev/null && exit 0
  sleep 1
done
cat "${RUNNER_TEMP}/registry-${n}.log"
echo "::error::the registry did not become healthy in 30s"
exit 1
