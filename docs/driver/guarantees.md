# Guarantees

| `--guarantee` | Promise |
|---|---|
| `on-demand` (default) | Downloaded when first read; a clear error if impossible |
| `strict` | Verified again on every open; only fully verifiable commits |
| `offline` | Never uses the network; missing files are listed at mount time |
| `complete` | Everything downloaded, verified and kept before the mount is ready, or the mount fails |

No mode ever serves unverified data.
