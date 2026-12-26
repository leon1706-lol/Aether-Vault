# AVFS

A mount is a folder that shows one commit. Listing and `stat` never download anything; reading a file fetches the pieces that
range touches, verifies them and keeps them in the cache. Files carry the commit's time and are read-only unless you ask for
an [overlay](writable-overlay.md).

Pieces are layers (safetensors, GGUF), chunks, or whole files; files over 16 MiB committed with block checksums can be read
in 1 MiB blocks. Older commits without them fetch the whole piece before the first byte.
