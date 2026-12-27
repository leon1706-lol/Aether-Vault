# Restore points

Editable mounts get a restore point every ten minutes when something changed, and before a commit, discard or restore; up to
24 are kept. `av fs restore-point list|create|restore ./w`. The present state is saved before going back.
