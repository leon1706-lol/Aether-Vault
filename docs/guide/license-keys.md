# License keys

!!! info "AV Main"
    This guide needs AV Main (`pip install aether-vault` or `av edition --set main`).

A license key (`AVLIC1.…`) lets a company use its plan on its own server. It is signed and checked offline.

```bash
av license install KEY     # or a path to a file holding it
av license show
av license remove
```

- A key names the firm, plan, users, features, start and end, and optionally one computer. It runs one year at most.
- A paying workspace can download a key for its own server, valid until the paid month ends plus 14 days.
- Revoking works only for servers that are online.
- After it expires there are 14 days of grace, then the workspace is read-only.
