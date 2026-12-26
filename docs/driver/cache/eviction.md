# Eviction

Pinned and open entries are never removed. Among the rest, data read once goes before data read repeatedly, data a sequential
reader has passed goes first, and priorities apply. Eviction removes no more than needed (proven in `DriverEvict`). With the
performance profile a file read in full again and again also gets one contiguous copy, counted in the budget and evicted
first.
