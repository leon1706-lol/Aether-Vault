# Cache

Verified objects live in `~/.aether-vault/driver/cache/`, small ones also in memory. A local repository's mount fills the
repository's own object store, like `av fetch`. The files are the truth: a lost index is rebuilt from them, and a rebuilt
index grants no rights. `av driver cache status`, `stats`, `verify`, `clear`.

## Mount index

The first mount of a version writes its file list as one memory-mapped file, `<driver home>/index/<commit>.avix`, and
later mounts open that instead of reading the version again. It is used only when its hash matches the one in the cache
database; anything wrong means it is deleted and rebuilt from the commit. Strict mounts always read the commit. The files
count in the cache budget and show in `av driver cache status`.
