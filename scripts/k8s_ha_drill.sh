#!/usr/bin/env bash
# Kubernetes HA drill: the Helm chart on a real (kind) cluster with two replicas, one pod deleted under write load.
# Asserts: the Service stays writable (no failed write after retries), the migration Job completed, the replaced
# pod comes back Ready, and the registry is healthy afterwards.
#
# Needs: kind (cluster already created), kubectl, helm, docker. Env: IMAGE (default aether-vault-engine:drill; built
# from ./Dockerfile when absent), KIND_CLUSTER (default: the current kubectl context's cluster name).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"
IMAGE="${IMAGE:-aether-vault-engine:drill}"
RELEASE=av
# The chart requires auth by default; this token only ever exists in the throwaway drill cluster.
DRILL_TOKEN="drill-$(date +%s)-$RANDOM"
log()  { printf '\n[k8s-ha-drill] %s\n' "$*"; }
pass() { printf '[PASS] %s\n' "$*"; }
die()  { printf '[FAIL] %s\n' "$*" >&2; exit 1; }

dump() {
  kubectl get pods -o wide || true
  kubectl logs -l app.kubernetes.io/name=aether-vault --tail=200 --all-containers || true
  kubectl logs job/av-load --tail=50 || true
}
trap 'rc=$?; [ $rc -ne 0 ] && dump; exit $rc' EXIT

if ! docker image inspect "$IMAGE" >/dev/null 2>&1; then
  log "building $IMAGE"
  docker build --target engine -t "$IMAGE" .
fi
log "loading $IMAGE into the cluster"
kind load docker-image "$IMAGE" ${KIND_CLUSTER:+--name "$KIND_CLUSTER"}

log "Postgres + Redis"
kubectl apply -f deploy/k8s-drill/deps.yaml
kubectl rollout status deploy/postgres deploy/redis --timeout=180s

repo="${IMAGE%:*}"; tag="${IMAGE##*:}"
log "helm install (2 replicas, Redis rate limiting, migration hook)"
helm install "$RELEASE" deploy/helm/aether-vault --wait --timeout 300s \
  --set fullnameOverride=av --set replicaCount=2 \
  --set image.repository="$repo" --set image.tag="$tag" --set image.pullPolicy=Never \
  --set engine.role=server --set auth.apiToken="$DRILL_TOKEN" \
  --set database.url="postgresql+asyncpg://av_user:av_password@postgres:5432/aether_vault" \
  --set redis.url="redis://redis:6379/0" \
  --set rateLimit.backend=redis --set authSpike.backend=redis
kubectl get pods -l app.kubernetes.io/name=aether-vault
[ "$(kubectl get pods -l app.kubernetes.io/name=aether-vault --field-selector=status.phase=Running -o name | wc -l)" -ge 2 ] \
  || die "expected two running replicas"
pass "two replicas Running, migration hook done"

log "write load through the Service"
kubectl create secret generic av-load-token --from-literal=token="$DRILL_TOKEN"
kubectl apply -f deploy/k8s-drill/load.yaml
kubectl wait --for=condition=ready pod -l job-name=av-load --timeout=120s
sleep 10
victim="$(kubectl get pods -l app.kubernetes.io/name=aether-vault -o jsonpath='{.items[0].metadata.name}')"
log "deleting $victim mid-load"
kubectl delete pod "$victim" --wait=false
kubectl wait --for=condition=complete job/av-load --timeout=180s || die "the writer job did not finish cleanly"
result="$(kubectl logs job/av-load | tail -1)"
echo "$result"
case "$result" in *"failed=0"*) pass "no failed write across the pod kill";; *) die "writes failed: $result";; esac

kubectl rollout status deploy/av --timeout=180s
[ "$(kubectl get pods -l app.kubernetes.io/name=aether-vault --field-selector=status.phase=Running -o name | wc -l)" -ge 2 ] \
  || die "the replacement pod did not come back"
pass "replacement pod Ready"

ok="${result#ok=}"; ok="${ok%% *}"
[ "$ok" -gt 20 ] || die "too few writes landed ($ok) for the drill to mean anything"
kubectl run av-verify --rm -i --restart=Never --image=alpine:3.20 --command -- sh -c \
  'apk add --no-cache curl >/dev/null && curl -fsS http://av:8000/api/health' >/dev/null || die "health check failed after recovery"
pass "registry healthy after recovery ($ok objects written)"
