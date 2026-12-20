# Cloud sync

Available in AV Lite and AV Main.

!!! note "Not open yet"
    The hosted cloud is not on sale. The commands work against any server running in cloud mode.

```bash
av cloud on        # keep a copy of this repository's commits in the cloud
av cloud status    # whether it is on, and what still waits
av cloud sync      # upload everything the cloud does not have yet
av cloud off       # stop uploading; the cloud copy stays
```

Sync is off until you turn it on, per repository. It adds a remote named `cloud` next to `origin`. A commit is queued for it
and uploaded by the daemon or the next `av push`, so committing does not get slower. Offline work is never lost.
If `origin` already is the cloud, nothing is sent twice. A project belongs to one cloud workspace.
