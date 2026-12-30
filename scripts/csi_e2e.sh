#!/usr/bin/env bash
# The Kubernetes driver end to end, in a kind cluster of its own that is deleted afterwards (KEEP=1 keeps it).
# Needs the images aether-vault-engine:$TAG and aether-vault-csi:$TAG, plus kind, kubectl and helm.
#   bash scripts/csi_e2e.sh
set -euo pipefail
export MSYS_NO_PATHCONV=1

TAG="${TAG:-1.15.0}"
CLUSTER="${CLUSTER:-av-csi-e2e}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
CHART="deploy/helm/av-csi"
TOKEN="e2e-admin-token"
SERVER="http://av-registry.av-registry.svc.cluster.local:8000"
K="kubectl --context kind-$CLUSTER"
cd "$ROOT"

fail() { echo "FAIL: $*" >&2; $K get pods -A >&2 || true; $K -n av-csi logs ds/av-csi-node -c av-csi --all-pods --prefix --tail=60 >&2 || true; exit 1; }
ok() { echo "ok: $*"; }
cleanup() { [ "${KEEP:-0}" = 1 ] || kind delete cluster --name "$CLUSTER" >/dev/null 2>&1 || true; }
trap cleanup EXIT

kind create cluster --name "$CLUSTER" --wait 180s --config - >/dev/null <<EOF
kind: Cluster
apiVersion: kind.x-k8s.io/v1alpha4
nodes: [{role: control-plane}, {role: worker}, {role: worker}]
EOF
NODE1="$CLUSTER-worker"
NODE2="$CLUSTER-worker2"
kind load docker-image --name "$CLUSTER" "aether-vault-engine:$TAG" "aether-vault-csi:$TAG" >/dev/null

# -- a registry with its database -----------------------------------------------------------------------------------------
$K create namespace av-registry >/dev/null
$K -n av-registry apply -f - >/dev/null <<EOF
apiVersion: v1
kind: Pod
metadata: {name: db, labels: {app: db}}
spec:
  containers:
    - name: db
      image: postgres:16-alpine
      env:
        - {name: POSTGRES_USER, value: av_user}
        - {name: POSTGRES_PASSWORD, value: av_password}
        - {name: POSTGRES_DB, value: aether_vault}
      readinessProbe: {exec: {command: [pg_isready, -U, av_user, -d, aether_vault, -h, 127.0.0.1]}, periodSeconds: 2}
---
apiVersion: v1
kind: Service
metadata: {name: db}
spec: {selector: {app: db}, ports: [{port: 5432}]}
---
apiVersion: v1
kind: Pod
metadata: {name: redis, labels: {app: redis}}
spec: {containers: [{name: redis, image: "redis:7-alpine"}]}
---
apiVersion: v1
kind: Service
metadata: {name: redis}
spec: {selector: {app: redis}, ports: [{port: 6379}]}
EOF
$K -n av-registry wait pod/db pod/redis --for=condition=Ready --timeout=240s >/dev/null
$K -n av-registry apply -f - >/dev/null <<EOF
apiVersion: v1
kind: Pod
metadata: {name: registry, labels: {app: av-registry}}
spec:
  containers:
    - name: engine
      image: aether-vault-engine:$TAG
      imagePullPolicy: Never
      env:
        - {name: AV_ENGINE_ROLE, value: server}
        - {name: AV_DATA_DIR, value: /data}
        - {name: DATABASE_URL, value: "postgresql+asyncpg://av_user:av_password@db:5432/aether_vault"}
        - {name: AV_APP_DATABASE_URL, value: "postgresql+asyncpg://av_app:av_app_password@db:5432/aether_vault"}
        - {name: REDIS_URL, value: "redis://redis:6379/0"}
        - {name: AV_API_TOKEN, value: $TOKEN}
        - {name: AV_NO_DAEMON, value: "1"}
      readinessProbe: {httpGet: {path: /api/ready, port: 8000}, periodSeconds: 3}
      volumeMounts: [{name: data, mountPath: /data}]
  securityContext: {fsGroup: 10001}
  volumes: [{name: data, emptyDir: {}}]
---
apiVersion: v1
kind: Service
metadata: {name: av-registry}
spec: {selector: {app: av-registry}, ports: [{port: 8000}]}
EOF
$K -n av-registry wait pod/registry --for=condition=Ready --timeout=300s >/dev/null || { $K -n av-registry logs registry --tail=60 >&2; fail "registry not ready"; }
ok "registry is up"

# the client inside the registry's pod signs in with the shared token
inside() { $K -n av-registry exec -i registry -- sh -c "export AV_ACCESS_TOKEN=$TOKEN AV_ACCESS_TOKEN_URL=http://localhost:8000; $1"; }
project() {  # name, content -> pushes one version and prints the project id
  inside "set -e; rm -rf /tmp/$1; mkdir -p /tmp/$1; cd /tmp/$1; av init >/dev/null; printf '%s\n' '$2' > data.txt
          head -c 3000000 /dev/urandom > big.bin; av add . >/dev/null; av commit -m one >/dev/null
          python -c 'import json; print(json.load(open(\".av/config\"))[\"project_id\"])'"
}
A="$(project a secret-of-team-a | tail -1)"
B="$(project b secret-of-team-b | tail -1)"
[ -n "$A" ] && [ -n "$B" ] && [ "$A" != "$B" ] || fail "two projects expected, got '$A' and '$B'"
BIG_A="$(inside 'sha256sum /tmp/a/big.bin' | cut -d' ' -f1)"
for id in "$A" "$B"; do
  inside "python -c 'import urllib.request as u; print(u.urlopen(u.Request(\"http://localhost:8000/api/projects\", headers={\"Authorization\": \"Bearer $TOKEN\"})).read().decode())'" \
    </dev/null | grep -q "$id" || fail "project $id did not reach the registry"
done
ok "two projects pushed"

ISSUER="$($K get --raw /.well-known/openid-configuration | python -c 'import json,sys; print(json.load(sys.stdin)["issuer"])')"
$K get --raw /openid/v1/jwks | inside 'cat > /tmp/jwks.json'
inside "cd /tmp/a; av driver workload issuer add kind --issuer $ISSUER --jwks-file /tmp/jwks.json >/dev/null
        av driver workload bind --issuer kind --namespace team-a --service-account trainer --project $A >/dev/null
        av driver workload bind --issuer kind --namespace team-b --service-account trainer --project $B >/dev/null"
ok "service accounts bound"

# -- the driver -------------------------------------------------------------------------------------------------------------
$K create namespace av-csi >/dev/null
$K -n av-csi create secret generic metrics --from-literal=token=scrape-token >/dev/null
helm --kube-context "kind-$CLUSTER" install av-csi "$CHART" -n av-csi \
  --set image.repository=aether-vault-csi --set image.tag="$TAG" --set image.pullPolicy=Never \
  --set "node.allowInsecureRegistries={$SERVER}" --set metrics.enabled=true --set metrics.tokenSecret=metrics \
  --set peers.enabled=true --set "peers.registry=$SERVER" >/dev/null
$K -n av-csi rollout status ds/av-csi-node --timeout=240s >/dev/null || fail "node plugin not ready"
$K -n av-csi rollout status deploy/av-csi-controller --timeout=240s >/dev/null || fail "controller not ready"
ok "driver installed"

pod() {  # namespace, name, service account, extra volume attributes, node
  $K -n "$1" apply -f - >/dev/null <<EOF
apiVersion: v1
kind: Pod
metadata: {name: $2}
spec:
  nodeName: ${5:-$NODE1}
  serviceAccountName: $3
  terminationGracePeriodSeconds: 1
  containers:
    - name: c
      image: busybox:1.36
      command: [sh, -c, "sleep 3600"]
      securityContext: {runAsUser: 1234}
      volumeMounts: [{name: v, mountPath: /data, readOnly: true}]
  volumes:
    - name: v
      csi:
        driver: csi.aether-vault.io
        readOnly: true
        volumeAttributes: {server: "$SERVER", ref: main${4:+, $4}}
EOF
}
for ns in team-a team-b; do
  $K create namespace "$ns" >/dev/null
  $K -n "$ns" create serviceaccount trainer >/dev/null
  $K -n "$ns" create serviceaccount stranger >/dev/null
done
pod team-a reader trainer
pod team-b reader trainer
$K -n team-a wait pod/reader --for=condition=Ready --timeout=240s >/dev/null || fail "team-a's pod did not start"
$K -n team-b wait pod/reader --for=condition=Ready --timeout=240s >/dev/null || fail "team-b's pod did not start"
read_in() { $K -n "$1" exec reader -- sh -c "$2"; }
[ "$(read_in team-a 'cat /data/data.txt')" = secret-of-team-a ] || fail "team-a reads the wrong data"
[ "$(read_in team-b 'cat /data/data.txt')" = secret-of-team-b ] || fail "team-b reads the wrong data"
[ "$(read_in team-a 'sha256sum /data/big.bin' | cut -d' ' -f1)" = "$BIG_A" ] || fail "big.bin differs from the commit"
if read_in team-a 'echo x > /data/data.txt' >/dev/null 2>&1; then fail "a volume could be written"; fi
ok "each team reads its own project, verified and read-only"

# -- a project brought over by `av migrate` is mounted like any other -----------------------------------------------------
M="$(inside 'set -e; rm -rf /tmp/src /tmp/moved; git init -q -b main /tmp/src; cd /tmp/src
             echo migrated-from-git > data.txt; git add data.txt
             git -c user.name=e2e -c user.email=e2e@example.invalid commit -qm one
             av migrate from git /tmp/src --into /tmp/moved --yes --push >/dev/null
             python -c "import json; print(json.load(open(\"/tmp/moved/.av/config\"))[\"project_id\"])"' | tail -1)"
[ -n "$M" ] || fail "the migration left no project"
inside "cd /tmp/a; av driver workload bind --issuer kind --namespace team-m --service-account trainer --project $M >/dev/null"
$K create namespace team-m >/dev/null
$K -n team-m create serviceaccount trainer >/dev/null
pod team-m reader trainer
$K -n team-m wait pod/reader --for=condition=Ready --timeout=240s >/dev/null || fail "the migrated project did not mount"
[ "$(read_in team-m 'cat /data/data.txt')" = migrated-from-git ] || fail "wrong data in the migrated project"
$K -n team-m delete pod reader --wait=true --timeout=120s >/dev/null
ok "a migrated project is mounted through the driver"

refused() {  # namespace, pod, service account, extra attributes, what it shows
  pod "$1" "$2" "$3" "${4:-}"
  for _ in $(seq 60); do
    if $K -n "$1" get events --field-selector "involvedObject.name=$2" -o jsonpath='{.items[*].message}' | grep -q "MountVolume.SetUp failed"; then
      [ "$($K -n "$1" get pod "$2" -o jsonpath='{.status.phase}')" != Running ] || fail "$5: the pod runs"
      $K -n "$1" delete pod "$2" --wait=false >/dev/null; ok "$5 is refused"; return 0
    fi
    sleep 2
  done
  fail "$5 was not refused"
}
refused team-a foreign trainer "project: \"$B\"" "another team's project"
refused team-a unbound stranger "" "a service account without a binding"
refused team-a odd trainer "colour: red" "an unknown volume attribute"

$K -n team-b delete pod reader --wait=true --timeout=120s >/dev/null || fail "a pod with a volume could not be deleted"
NODE_POD="$($K -n av-csi get pod -l app.kubernetes.io/component=node --field-selector "spec.nodeName=$NODE1" -o jsonpath='{.items[0].metadata.name}')"
in_node() { $K -n av-csi exec "$NODE_POD" -c av-csi -- sh -c "$1"; }
[ "$(in_node 'ls /var/lib/av-csi | wc -l')" = 1 ] || fail "a deleted pod left its volume behind"
ok "a deleted pod leaves nothing"

METRICS="$(in_node "python -c \"import urllib.request as u; print(u.urlopen(u.Request('http://127.0.0.1:9478/metrics', headers={'Authorization': 'Bearer scrape-token'})).read().decode())\"")"
echo "$METRICS" | grep -q '^av_driver_mounts 1$' || fail "metrics: $METRICS"
if in_node "python -c \"import urllib.request as u; u.urlopen('http://127.0.0.1:9478/metrics')\"" >/dev/null 2>&1; then fail "metrics without token"; fi
ok "metrics need the token and count the volume"

# -- guarantees, sealed jobs and agent rules on a node ------------------------------------------------------------------------
pod team-a strict trainer "guarantee: strict"
$K -n team-a wait pod/strict --for=condition=Ready --timeout=240s >/dev/null || fail "no strict volume"
[ "$($K -n team-a exec strict -- cat /data/data.txt)" = secret-of-team-a ] || fail "wrong data with guarantee strict"
$K -n team-a delete pod strict --wait=true --timeout=120s >/dev/null
ok "a strict volume reads its data"

in_node 'set -eu
export HOME=/tmp/j/home AV_HOME=/tmp/j/home AV_DRIVER_HOME=/tmp/j/drv AV_NO_DAEMON=1
mkdir -p /tmp/j/repo /tmp/j/m; cd /tmp/j/repo
av init --mode local >/dev/null; echo sealed-input > f.txt; av add f.txt >/dev/null; av commit -m one --no-upload >/dev/null
av driver enable >/dev/null; av driver enable fs >/dev/null
av driver job seal --repo . --ref main -o job.json >/dev/null
av driver job run job.json -- sh -c "cat \"\$1/f.txt\"" sh "{mount}" | grep -qx sealed-input
av driver job verify job.json >/dev/null; av driver job release job.json >/dev/null
av fs mount /tmp/j/m --repo . --ref main --guarantee offline >/dev/null; grep -qx sealed-input /tmp/j/m/f.txt; av fs unmount /tmp/j/m >/dev/null
token="$(av --output json driver agent create trainer | python -c "import json,sys; print(json.load(sys.stdin)[\"data\"][\"token\"])")"
av driver access deny trainer --mount frozen >/dev/null
if AV_AGENT_TOKEN="$token" av fs mount /tmp/j/m --repo . --ref main --name frozen >/dev/null 2>&1; then exit 1; fi
av driver stop >/dev/null' || fail "guarantee offline, sealed job or agent rule on a node"
ok "offline guarantee, a sealed job and an agent rule work on a node"

# -- restart of the node plugin ----------------------------------------------------------------------------------------------
$K -n av-csi rollout restart ds/av-csi-node >/dev/null
$K -n av-csi rollout status ds/av-csi-node --timeout=240s >/dev/null || fail "node plugin did not come back"
pod team-b reader trainer
$K -n team-b wait pod/reader --for=condition=Ready --timeout=240s >/dev/null || fail "no new volume after the restart"
[ "$(read_in team-b 'cat /data/data.txt')" = secret-of-team-b ] || fail "wrong data after the restart"
if [ "$(read_in team-a 'cat /data/data.txt' 2>/dev/null || true)" = secret-of-team-a ]; then
  ok "after a plugin restart the running pod reads again"
else
  echo "note: after a plugin restart a running pod without mountPropagation needs a restart (as documented)"
  $K -n team-a delete pod reader --wait=true --timeout=120s >/dev/null || fail "the old pod cannot be deleted"
  pod team-a reader trainer
  $K -n team-a wait pod/reader --for=condition=Ready --timeout=240s >/dev/null || fail "team-a's pod did not start again"
  [ "$(read_in team-a 'cat /data/data.txt')" = secret-of-team-a ] || fail "wrong data for the new pod"
  ok "after a plugin restart a restarted pod reads again"
fi

# -- a StorageClass volume ----------------------------------------------------------------------------------------------------
$K -n team-a create secret generic av-reader --from-literal=token="$TOKEN" >/dev/null
$K apply -f - >/dev/null <<EOF
apiVersion: storage.k8s.io/v1
kind: StorageClass
metadata: {name: av-a}
provisioner: csi.aether-vault.io
parameters:
  server: "$SERVER"
  ref: main
  project: "$A"
  csi.storage.k8s.io/provisioner-secret-name: av-reader
  csi.storage.k8s.io/provisioner-secret-namespace: team-a
---
apiVersion: v1
kind: PersistentVolumeClaim
metadata: {name: model, namespace: team-a}
spec: {accessModes: [ReadOnlyMany], storageClassName: av-a, resources: {requests: {storage: 1Gi}}}
---
apiVersion: v1
kind: Pod
metadata: {name: claimed, namespace: team-a}
spec:
  serviceAccountName: trainer
  terminationGracePeriodSeconds: 1
  containers:
    - {name: c, image: "busybox:1.36", command: [sleep, "3600"], volumeMounts: [{name: v, mountPath: /data}]}
  volumes: [{name: v, persistentVolumeClaim: {claimName: model, readOnly: true}}]
EOF
$K -n team-a wait pod/claimed --for=condition=Ready --timeout=240s >/dev/null || { $K -n team-a describe pvc model pod/claimed >&2; fail "the claimed volume did not start"; }
[ "$($K -n team-a exec claimed -- cat /data/data.txt)" = secret-of-team-a ] || fail "wrong data in the claimed volume"
PV="$($K -n team-a get pvc model -o jsonpath='{.spec.volumeName}')"
$K get pv "$PV" -o jsonpath='{.spec.csi.volumeAttributes.commit}' | grep -Eq '^[0-9a-f]{64}$' || fail "the ref was not pinned"
ok "a StorageClass volume is pinned to a commit"

# -- the other node asks its neighbour before the registry ------------------------------------------------------------------
downloads() { $K -n av-registry logs registry | grep -c '"GET /api/objects/' || true; }
BEFORE="$(downloads)"
[ "$BEFORE" -gt 0 ] || fail "the registry's log shows no downloads, so it cannot show that there are none now"
pod team-a neighbour trainer "" "$NODE2"
$K -n team-a wait pod/neighbour --for=condition=Ready --timeout=240s >/dev/null || fail "no volume on the second node"
[ "$($K -n team-a exec neighbour -- sha256sum /data/big.bin | cut -d' ' -f1)" = "$BIG_A" ] || fail "wrong data on the second node"
[ "$($K -n team-a exec neighbour -- cat /data/data.txt)" = secret-of-team-a ] || fail "wrong data on the second node"
[ "$(downloads)" = "$BEFORE" ] || fail "the second node downloaded from the registry: $BEFORE before, $(downloads) after"
ok "the second node got the data from its neighbour, not from the registry"
echo "ALL PASSED"
