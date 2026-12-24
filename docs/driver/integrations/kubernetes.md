# Kubernetes

A CSI driver (`deploy/helm/av-csi/`) mounts versions into pods, read-only; a ref is pinned to a commit when the volume is
made. With AV Main, a pod's service account is exchanged for a short read-only credential: an administrator adds the
cluster with `av driver workload issuer add` and lets a service account read a project with `av driver workload bind`.

```bash
av driver kubernetes manifest --server https://vault.example --ref v1 --project demo --service-account trainer
av driver kubernetes status
```

A cluster API server with a private address must be named in `AV_WORKLOAD_ISSUER_ALLOW` on the registry. A restarted node
plugin ends its mounts and makes them again.
