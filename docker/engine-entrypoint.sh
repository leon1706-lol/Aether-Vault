#!/bin/bash
# ============================================================================
# Aether-Vault Engine entrypoint — one container, all subservices.
#
# AV_ENGINE_ROLE dispatch:
#   all    (default) uvicorn registry (:8000) AND Next.js webui (:3000) in this
#          container. A dying subservice no longer always takes the whole
#          container down — see "Supervision" below.
#   server uvicorn only (the HA overlay scales the registry apart from the dashboard).
#   webui  node standalone server only (same).
#
# Supervision: shutdown (TERM/INT) forwards the signal to both children and waits up to
# AV_ENGINE_STOP_GRACE_SECS (default 25s) before SIGKILL (both compose files set
# `stop_grace_period: 30s` so this window is actually honored). In role=all, one
# subservice dying restarts just that subservice, bounded by a restart budget
# (AV_ENGINE_MAX_RESTARTS within AV_ENGINE_RESTART_WINDOW_SECS) so a genuinely broken
# build still shuts the engine down instead of crash-looping forever.
# ============================================================================
set -u

ROLE="${AV_ENGINE_ROLE:-all}"

# The role, for /engine-healthcheck.sh. /tmp is the writable scratch path of the unprivileged, read-only image.
printf '%s' "$ROLE" > /tmp/av-engine-role 2>/dev/null || true

STOP_GRACE_SECS="${AV_ENGINE_STOP_GRACE_SECS:-25}"
RESTART_SUBSERVICE="${AV_ENGINE_RESTART_SUBSERVICE:-1}"
MAX_RESTARTS="${AV_ENGINE_MAX_RESTARTS:-5}"
RESTART_WINDOW_SECS="${AV_ENGINE_RESTART_WINDOW_SECS:-300}"

WEBUI_PID=""
SERVER_PID=""
WORKER_PID=""

shutdown() {
  trap - TERM INT
  echo "[engine] shutting down (grace ${STOP_GRACE_SECS}s)..." >&2
  # a migration cut off here is continued by whichever worker takes the job next
  [ -n "$WORKER_PID" ] && kill -TERM "$WORKER_PID" 2>/dev/null
  [ -n "$WEBUI_PID" ] && kill -TERM "$WEBUI_PID" 2>/dev/null
  [ -n "$SERVER_PID" ] && kill -TERM "$SERVER_PID" 2>/dev/null

  local waited=0
  while [ "$waited" -lt "$STOP_GRACE_SECS" ]; do
    local still_alive=0
    [ -n "$WEBUI_PID" ] && kill -0 "$WEBUI_PID" 2>/dev/null && still_alive=1
    [ -n "$SERVER_PID" ] && kill -0 "$SERVER_PID" 2>/dev/null && still_alive=1
    [ "$still_alive" -eq 0 ] && break
    sleep 1
    waited=$((waited + 1))
  done

  if [ -n "$WEBUI_PID" ] && kill -0 "$WEBUI_PID" 2>/dev/null; then
    echo "[engine] webui did not exit within ${STOP_GRACE_SECS}s — SIGKILL" >&2
    kill -KILL "$WEBUI_PID" 2>/dev/null
  fi
  if [ -n "$SERVER_PID" ] && kill -0 "$SERVER_PID" 2>/dev/null; then
    echo "[engine] server did not exit within ${STOP_GRACE_SECS}s — SIGKILL" >&2
    kill -KILL "$SERVER_PID" 2>/dev/null
  fi
  wait 2>/dev/null
  exit 0
}
trap shutdown TERM INT

# The web UI learns the registry's public address when the container starts, not when the image is built.
write_web_config() {
  local public="${AV_WEB_ROOT:-/webui}/public"
  if [ -n "${AV_PUBLIC_URL:-}" ] && [ -d "$public" ]; then
    python -c 'import json, os; print("window.__AV_CONFIG__ = " + json.dumps({"apiUrl": os.environ["AV_PUBLIC_URL"]}) + ";")' \
      > "$public/av-config.js"
  fi
}

start_webui() {
  write_web_config
  # V1.6.3: bound V8's old-space heap. Next's standalone server idles well under 100 MB
  # (measured, development/MEMORY.md); without a cap node sizes its heap to the HOST's
  # RAM and only collects late. AV_WEBUI_NODE_HEAP_MB=0 leaves node's default.
  local heap="${AV_WEBUI_NODE_HEAP_MB:-256}"
  if [ "$heap" != "0" ]; then
    export NODE_OPTIONS="--max-old-space-size=${heap}${NODE_OPTIONS:+ $NODE_OPTIONS}"
  fi
  echo "[engine] starting webui (node /webui/server.js) on :${WEBUI_PORT:-3000}, node heap cap=${heap}MB"
  (
    cd /webui || exit 1
    exec node server.js
  ) &
  WEBUI_PID=$!
}

start_server() {
  # V1.6.0: AV_UVICORN_WORKERS (default 1, unchanged behavior) -- see infrastructure.md
  # before raising this above 1. Each worker is a SEPARATE process with its own in-memory
  # state (the default WindowRateLimiter's buckets, the webhook queue-depth metric, ...);
  # AV_RATE_LIMIT_BACKEND=redis/AV_AUTH_SPIKE_BACKEND=redis exist specifically to make that
  # state correct across replicas/workers, same as the documented HA Contract for N>1
  # container replicas -- N>1 workers in ONE container has the identical failure mode.
  local workers="${AV_UVICORN_WORKERS:-1}"
  # V1.6.3: AV_UVICORN_LIMIT_CONCURRENCY (unset = uvicorn's unlimited) caps in-flight
  # requests per worker -- 503 beyond it, instead of N concurrent uploads each holding
  # their 4 MiB buffer plus a DB session. The low-memory .env sets it to 32.
  local extra=()
  if [ -n "${AV_UVICORN_LIMIT_CONCURRENCY:-}" ]; then
    extra+=(--limit-concurrency "${AV_UVICORN_LIMIT_CONCURRENCY}")
  fi
  echo "[engine] starting server (uvicorn av_server.server:app) on :8000, workers=${workers}${AV_UVICORN_LIMIT_CONCURRENCY:+, limit-concurrency=${AV_UVICORN_LIMIT_CONCURRENCY}}"
  python -m uvicorn av_server.server:app --host 0.0.0.0 --port 8000 --workers "${workers}" "${extra[@]}" &
  SERVER_PID=$!
}

# Organisation migration jobs run in this container only when asked for (AV_MIGRATION_WORKER=1, with AV_API_TOKEN).
start_worker() {
  [ "${AV_MIGRATION_WORKER:-0}" = "1" ] || return 0
  echo "[engine] starting the migration worker" >&2
  (
    trap 'kill "$child" 2>/dev/null; exit 0' TERM INT
    while true; do
      python -m av_cli.main migrate worker --server "http://127.0.0.1:8000" --work "${AV_DATA_DIR:-/data}/migration-work" &
      child=$!
      wait "$child"
      sleep 30 &
      child=$!
      wait "$child"
    done
  ) &
  WORKER_PID=$!
}

# Sliding-window restart budget shared by both subservices. Sets a global instead of
# `echo`ing a return value: `count=$(record_restart)` would fork a subshell, so the
# RESTART_TIMES mutation would vanish the instant it exited and the budget would never
# accumulate across restarts.
RESTART_TIMES=()
RESTART_COUNT=0
record_restart() {
  local now pruned=() t
  now=$(date +%s)
  for t in "${RESTART_TIMES[@]:-}"; do
    [ -z "$t" ] && continue
    if [ $((now - t)) -lt "$RESTART_WINDOW_SECS" ]; then
      pruned+=("$t")
    fi
  done
  pruned+=("$now")
  RESTART_TIMES=("${pruned[@]}")
  RESTART_COUNT=${#RESTART_TIMES[@]}
}

case "$ROLE" in
  webui)
    start_webui
    wait "$WEBUI_PID"
    ;;
  server)
    start_server
    start_worker
    wait "$SERVER_PID"
    ;;
  all)
    start_webui
    start_server
    start_worker
    while true; do
      wait -n "$WEBUI_PID" "$SERVER_PID"
      exit_code=$?

      dead=""
      if ! kill -0 "$WEBUI_PID" 2>/dev/null; then
        dead="webui"
      elif ! kill -0 "$SERVER_PID" 2>/dev/null; then
        dead="server"
      fi
      if [ -z "$dead" ]; then
        # Spurious wake (e.g. a signal delivered to the shell itself) — the trap handles
        # real termination; both children are still alive, so just keep waiting.
        continue
      fi
      echo "[engine] subservice '$dead' exited (status $exit_code)" >&2

      if [ "$RESTART_SUBSERVICE" != "1" ]; then
        echo "[engine] AV_ENGINE_RESTART_SUBSERVICE is off — shutting down the engine" >&2
        shutdown
      fi

      record_restart
      if [ "$RESTART_COUNT" -gt "$MAX_RESTARTS" ]; then
        echo "[engine] '$dead' exceeded $MAX_RESTARTS restarts within ${RESTART_WINDOW_SECS}s" \
             "— giving up, shutting down the engine" >&2
        shutdown
      fi
      echo "[engine] restarting '$dead' ($RESTART_COUNT/$MAX_RESTARTS restarts within ${RESTART_WINDOW_SECS}s)..." >&2
      if [ "$dead" = "webui" ]; then
        start_webui
      else
        start_server
      fi
    done
    ;;
  *)
    echo "[engine] unknown AV_ENGINE_ROLE '$ROLE' (expected all|server|webui)" >&2
    exit 1
    ;;
esac
