# Remote hydration

With `--repo remote://NAME` nothing needs to be cloned. Pieces are downloaded on first read with your own credentials, in
ranges where possible, retried with back-off, verified, and cached. A rejected credential is never retried. Offline, cached
data keeps working and missing data is an input/output error, never another version's bytes.
