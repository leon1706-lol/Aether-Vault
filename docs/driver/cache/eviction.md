# Eviction

Pinned and open entries are never removed. The rest is dropped in this order:

1. Lower priority first. Data a sequential reader has passed has the lowest.
2. Within a priority, what read-ahead expects to be read next goes last, for 10 minutes at most.
3. Then data read once goes before data read again. Data read again may hold 80% of the budget; beyond that its oldest
   moves back among the data read once, and one more read brings it back.
4. Then the longest unused goes first.

Eviction removes no more than needed. These rules are proven in `DriverEvict`. With the performance profile a file read in full
again and again also gets one contiguous copy, counted in the budget and evicted first.
