# Training patterns

```bash
av driver workload train run1 --pattern shard --shards "data/*.tar"
av fs mount ./d --repo . --ref main --workload run1
```

`sequential` reads far ahead and drops what was passed; `shard` fetches the current shard and the next; `random` fetches
nothing ahead unless the sampler's order is known (`--seed`). A wrong hint costs speed only, never other bytes.
`av driver learn on` also remembers what a workload read, on this computer only, and fetches it ahead next time.
