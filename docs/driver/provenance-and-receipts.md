# Provenance and receipts

`av fs provenance FILE` says which commit, object and pieces a mounted file came from and which were verified; it downloads
nothing. `av fs receipt ./m --output-file r.json --sign --repo .` writes what the mount served; `av fs receipt verify r.json`
checks it. A receipt says what was handed out, not what a program did with it.
