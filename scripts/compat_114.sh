#!/usr/bin/env bash
# Checksum lists against the real AV 1.14: a 1.14 registry and a 1.14 client must take, hand out and verify commits that
# carry them. Everything runs in containers on a network of its own, with no published port, and is removed afterwards.
#   docker build --target engine -t aether-vault-engine:1.15.0 --build-arg AV_VERSION=1.16.0.dev0 .
#   bash scripts/compat_114.sh
set -euo pipefail
export MSYS_NO_PATHCONV=1

OLD="${OLD:-ghcr.io/leon1706-lol/aether-vault-engine:v1.14.0}"
NEW="${NEW:-aether-vault-engine:1.15.0}"
NET=av-compat
TOKEN=compat-token

fail() { echo "FAIL: $*" >&2; docker logs av-compat-registry 2>&1 | tail -30 >&2 || true; exit 1; }
ok() { echo "ok: $*"; }
cleanup() {
  docker rm -f av-compat-registry av-compat-db av-compat-redis >/dev/null 2>&1 || true
  docker volume rm av-compat-work >/dev/null 2>&1 || true
  docker network rm "$NET" >/dev/null 2>&1 || true
}
trap cleanup EXIT
cleanup

docker network create "$NET" >/dev/null
docker volume create av-compat-work >/dev/null
docker run -d --name av-compat-db --network "$NET" --network-alias db -e POSTGRES_USER=av_user -e POSTGRES_PASSWORD=av_password \
  -e POSTGRES_DB=aether_vault postgres:16-alpine >/dev/null
docker run -d --name av-compat-redis --network "$NET" --network-alias redis redis:7-alpine >/dev/null
for _ in $(seq 60); do docker exec av-compat-db pg_isready -U av_user -d aether_vault -h 127.0.0.1 >/dev/null 2>&1 && break; sleep 2; done
docker run -d --name av-compat-registry --network "$NET" --network-alias registry -e AV_ENGINE_ROLE=server -e AV_DATA_DIR=/tmp/data \
  -e DATABASE_URL=postgresql+asyncpg://av_user:av_password@db:5432/aether_vault \
  -e AV_APP_DATABASE_URL=postgresql+asyncpg://av_app:av_app_password@db:5432/aether_vault \
  -e REDIS_URL=redis://redis:6379/0 -e AV_API_TOKEN="$TOKEN" -e AV_NO_DAEMON=1 "$OLD" >/dev/null
ready() { docker exec av-compat-registry python -c 'import urllib.request as u; u.urlopen("http://localhost:8000/api/ready")' >/dev/null 2>&1; }
for _ in $(seq 90); do ready && break; sleep 2; done
ready || fail "the 1.14 registry did not start"
ok "a 1.14 registry is up"

client() {  # image, script
  docker run --rm --user 0 --network container:av-compat-registry -v av-compat-work:/work -w /work -e HOME=/tmp -e AV_REMOTE_URL=http://localhost:8000 \
    -e AV_ACCESS_TOKEN="$TOKEN" -e AV_API_TOKEN="$TOKEN" -e AV_ACCESS_TOKEN_URL=http://localhost:8000 -e AV_NO_DAEMON=1 -e AV_BLOCKLISTS=on \
    --entrypoint sh "$1" -ec "$2"
}

project="$(client "$NEW" '
  mkdir new && cd new && av init --mode local --yes --no-repl >/dev/null
  python -c "
import json, os, struct
n = 30 << 20  # over the 50 MB LFS threshold, each tensor over the 16 MiB list limit
head = json.dumps({k: {\"dtype\": \"U8\", \"shape\": [n], \"data_offsets\": [i * n, (i + 1) * n]} for i, k in enumerate((\"a\", \"b\"))}).encode()
open(\"big.safetensors\", \"wb\").write(struct.pack(\"<Q\", len(head)) + head + os.urandom(2 * n))"
  echo one > notes.txt
  av add . >/dev/null; av commit -m from-1.15 >/dev/null; av push >/dev/null
  grep -rl "\"blocks\"" .av/commits >/dev/null || { echo "no checksum list was written" >&2; exit 1; }
  sha256sum big.safetensors | cut -d" " -f1 > ../big.sha
  python -c "import json; print(json.load(open(\".av/config\"))[\"project_id\"])"' | tail -1)"
[ -n "$project" ] || fail "no project id"
ok "1.15 committed with checksum lists and pushed to the 1.14 registry"

client "$OLD" "
  av clone $project old --remote-url http://localhost:8000 >/dev/null
  cd old
  [ \"\$(sha256sum big.safetensors | cut -d' ' -f1)\" = \"\$(cat ../big.sha)\" ]
  av fsck >/dev/null
  echo two > notes.txt; av add . >/dev/null; av commit -m from-1.14 >/dev/null; av push >/dev/null" \
  || fail "the 1.14 client cannot clone, check and push on top"
ok "the 1.14 client cloned, verified and pushed on top"

client "$NEW" '
  cd new && av auth set-token "$AV_API_TOKEN" >/dev/null && av pull >/dev/null
  [ "$(cat notes.txt)" = two ] && [ "$(sha256sum big.safetensors | cut -d" " -f1)" = "$(cat ../big.sha)" ]
  av fsck >/dev/null' || fail "1.15 cannot pull what 1.14 pushed"
ok "1.15 pulled it back and fsck is clean"

client "$NEW" "
  av clone $project fresh --remote-url http://localhost:8000 >/dev/null
  cd fresh && [ \"\$(sha256sum big.safetensors | cut -d' ' -f1)\" = \"\$(cat ../big.sha)\" ] && av fsck >/dev/null" \
  || fail "a fresh 1.15 clone from the 1.14 registry is wrong"
ok "a fresh 1.15 clone from the 1.14 registry is complete"
echo "ALL PASSED"
