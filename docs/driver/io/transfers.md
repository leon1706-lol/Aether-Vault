# Transfers

Local and cached data first, then neighbours ([peers](../peer-sharing.md), [fabric](../fabric.md)) if enabled, then the
registry. Small pieces travel in batches, large ones in ranges. Interrupted downloads resume; a wrong hash is discarded.
Bandwidth limits apply overall and per workload. `av fetch` and `av pull` can use this engine with the setting
`io_use_for_cli` (off by default).
