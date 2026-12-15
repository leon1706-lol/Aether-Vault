# aether-vault Helm chart

Deploys the Aether-Vault engine (registry API + webui, one image, `AV_ENGINE_ROLE=all`)
to Kubernetes: a Deployment, Service, optional Ingress/HPA, a PodDisruptionBudget, and a
pre-install/pre-upgrade migration Job that brings the schema to head before any new
replica serves traffic.

## Verification status

Two layers back this chart:

- `helm template deploy/helm/aether-vault | kubeconform -strict` (the `helm-lint` CI job) checks every template
  against the Kubernetes API schema, for the default values and a multi-replica + ingress + autoscaling override set.
- `scripts/k8s_ha_drill.sh` (the weekly `Kubernetes HA Drill` workflow) installs the chart on a real kind cluster with
  two replicas, Postgres and Redis, deletes one pod under write load and asserts no write fails, the migration hook
  completes, and the replacement pod returns Ready. The last run wrote 278 objects with 0 failures. It found that a
  fresh install hung because the migration hook read a Secret that did not exist yet; the Secret is now a hook too.

The compose topology (`docker-compose.ha.yml` + `scripts/ha_drill.sh`) additionally proves zero double webhook delivery
and a globally enforced rate limit. The drill covers one node and a pod kill, not node loss, a Postgres failover or
a cloud load balancer.

## Prerequisites

This chart does NOT deploy Postgres or Redis — bring your own (a managed instance, or a
separate chart such as `bitnami/postgresql` / `bitnami/redis`). Provide connection
strings via `--set database.url=... --set redis.url=...` or, for anything beyond a demo,
via `database.existingSecret`/`redis.existingSecret` (see `values.yaml`) so credentials
never pass through `helm --set` or land in a values file.

## Quickstart

```bash
helm template deploy/helm/aether-vault \
  --set database.url=postgresql+asyncpg://av_user:av_password@postgres:5432/aether_vault \
  --set redis.url=redis://redis:6379/0 \
  | kubeconform -strict -summary

helm install av deploy/helm/aether-vault \
  --set database.url=postgresql+asyncpg://av_user:av_password@postgres:5432/aether_vault \
  --set redis.url=redis://redis:6379/0
```

## Multi-replica correctness

`replicaCount > 1` requires `rateLimit.backend=redis` (and, if `AV_AUTH_SPIKE_BACKEND` is
in play for your deployment, `authSpike.backend=redis` too) for the same reason
`docker-compose.ha.yml` sets it — see `rate_limit.py`'s own module docstring. `NOTES.txt`
warns at install/upgrade time if this is misconfigured.
