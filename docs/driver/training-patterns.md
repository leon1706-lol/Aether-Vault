# Training patterns

```bash
av driver workload train run1 --pattern shard --shards "data/*.tar"
av fs mount ./d --repo . --ref main --workload run1
```

`sequential` reads far ahead and drops what was passed; `shard` fetches the current shard and the next; `random` fetches
nothing ahead unless the sampler's order is known (`--seed`). A wrong hint costs speed only, never other bytes.
`av driver learn on` also remembers what a workload read, on this computer only, and fetches it ahead next time.

## See what would be downloaded

```bash
av fs plan --repo remote://llama --ref v2
av driver fs inspect model.safetensors --repo . --ref main
```

`plan` counts the pieces of a version that are cached, already in the repository, or still to download; it fetches nothing.
`inspect` says how one file is stored and which parts can be read without the rest.
