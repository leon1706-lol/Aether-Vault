# governance

Who did what, what may be deleted, and how to get it back: the audit trail, signed evidence packs, legal hold,
the trash, registry backups and archives, sealed deployment secrets, commit signing keys.

```bash
av hold set my-project --reason "open case"   # nothing can delete its data until the release
av audit verify                               # the hash chain of the audit trail
av verify <commit>                            # a commit's signature (AV Lite too)
```

Needs a registry for the audit, hold, trash and archive commands; AV Main except `av verify`. The checks every
deletion path runs stay with the server (`av_server/holds.py`, `av_server/trash.py`).
