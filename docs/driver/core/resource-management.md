# Resources

Limits come from the [profile](../configuration.md) and are capped by free memory and disk. Workers, requests and bytes in
flight are bounded; a reader waits instead of buffering without limit. Named workloads can have their own caps
(`av driver workload register NAME --bandwidth-mbps N --cache-gb N`).

When nothing is mounted nothing runs. See [quiet mode](../quiet-mode.md) for games, presentations and battery power.
