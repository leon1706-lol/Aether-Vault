# Sharing between your own computers

```bash
av driver enable peer
av driver peer pair                 # on PC A: prints a one-time code, valid ten minutes
av driver peer pair CODE            # on PC B
av driver peer share ./repo         # nothing is shared until you say so
av driver peer revoke NAME
```

Paired more than one computer before Driver 1.1.0? Revoke each with `av driver peer revoke` and pair again, or only one of
them gets in.

TLS 1.3 with both certificates pinned, private addresses only, sharing pauses on a public Windows network. Received data is
verified like any other, so a peer can only be slow, never wrong. Windows may ask about the firewall; nothing is changed
silently. Cluster nodes of the CSI driver find each other through a headless Service's DNS names.
