# Cache

Verified objects live in `~/.aether-vault/driver/cache/`, small ones also in memory. A local repository's mount fills the
repository's own object store, like `av fetch`. The files are the truth: a lost index is rebuilt from them, and a rebuilt
index grants no rights. `av driver cache status`, `stats`, `verify`, `clear`.
