# Archives

With `--archives`, `data.tar.contents/` appears beside `data.tar` (also `.zip`). Reading one member fetches only its blocks.
`.tar.gz` and similar stay plain files. Names that escape, links out, overlapping or encrypted members and extreme
compression are refused.

The list of members is read from the archive when its folder is first opened. A commit made with checksum lists on
(`AV_BLOCKLISTS=on`, off by default) stores it for `.zip` and `.tar` files over 16 MiB that are stored as artifacts, so the
folder opens without reading the archive. A stored list passes the same checks as one read from the archive.

For versions that stored none, `av driver cache warm --repo . --ref v1 --archives` reads each list once and keeps it in the
Driver's cache folder; mounts then open those folders at once. `av driver cache clear` removes the kept lists.
