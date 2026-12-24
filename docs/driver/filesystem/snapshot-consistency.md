# Snapshot consistency

A mount is pinned to the commit its ref named at mount time. Pushes, branch moves and failures change neither the commit nor
a byte of what is shown (proven in `DriverPinned`). `av fs refresh` is the only way to move, and it refuses while files are
open, naming them.
