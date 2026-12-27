# av-csi

AV Driver for Kubernetes: a version of an Aether-Vault project as a read-only volume.

```bash
helm install av-csi deploy/helm/av-csi -n av-csi --create-namespace
av driver workload issuer add prod --issuer https://kubernetes.default.svc.cluster.local --jwks-file cluster-jwks.json
av driver workload bind --issuer prod --namespace team-a --service-account trainer --project <project-id>
```

A pod:

```yaml
volumes:
  - name: model
    csi:
      driver: csi.aether-vault.io
      readOnly: true
      volumeAttributes: {server: "https://registry.example.com", ref: "v3"}
```

Volume attributes: `server`, `ref` or `commit`, `project` (needed when the service account is bound to several),
`guarantee` (default `complete`), `cacheLimitGb`, `bandwidthMbps`. Anything else is refused.

- A `ref` is resolved when the volume is mounted (or created, for a StorageClass) and stays on that commit.
- Restarting the node plugin ends its mounts. They are made again at once, but a running pod keeps seeing the old, dead mount
  unless its `volumeMounts` entry has `mountPropagation: HostToContainer`; without that, restart the pod.
- The node plugin is privileged: it needs FUSE and mounts that the kubelet can see. The controller never sees data.
