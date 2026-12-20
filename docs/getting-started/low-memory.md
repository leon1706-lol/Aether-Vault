# Low-memory mode

AV Lite runs no background daemon by default. On a small machine also run `av hardware profile --set lowmem`.

Every memory-relevant path is bounded and has a knob. The measured envelope lives in
[`development/MEMORY.md`](https://github.com/leon1706-lol/Aether-Vault/blob/master/development/MEMORY.md); `av doctor --resources` prints
the live picture for your machine and recommends settings. On the 3.9 GB reference box, staging peaked at 160 MB, then 97 MB, then 33 MB
with the first two knobs below; a 1 GiB safetensors `add` peaks at 63 MB regardless of size.

## CLI knobs

| Knob | Effect |
|---|---|
| `AV_STAGE_WORKERS_MAX=2` | hard cap on parallel staging workers; the automatic cap is `(free RAM - AV_STAGE_RESERVE_MB) / (AV_STAGE_BUFFER_MB + 2)` |
| `AV_STAGE_BUFFER_MB=8` | stream any safetensors layer larger than 8 MiB through a temp file instead of RAM (default 32) |
| `AV_STAGE_RESERVE_MB=512` | keep more free RAM out of the automatic worker cap (default 256) |
| `AV_NO_DAEMON=1` | no resident daemon; `AV_DAEMON_TRIM_SECS=5` trims it sooner instead |

## Registry stack

Every compose file interpolates these from the `.env` next to it. A block for a small machine:

```
AV_ENGINE_ROLE=server            # API only, no Next.js process
AV_ENGINE_MEM_LIMIT=512M
AV_DB_MEM_LIMIT=192M
AV_REDIS_MEM_LIMIT=128M
AV_PG_SHARED_BUFFERS=32MB
AV_PG_MAX_CONNECTIONS=40
AV_DB_POOL_SIZE=3
AV_DB_MAX_OVERFLOW=5
AV_REDIS_MAXMEMORY=64mb
AV_HEALTHCHECK_INTERVAL=60s
AV_UVICORN_LIMIT_CONCURRENCY=32
AV_WEBUI_NODE_HEAP_MB=192
```

On Windows, Docker Desktop's WSL VM bounds memory, not the container limits: put `[wsl2]` / `memory=1200MB` / `swap=1024MB` in
`%USERPROFILE%\.wslconfig` and run `wsl --shutdown` once.

## Running the suite and benchmarks

```bash
python scripts/run_tests_lowmem.py
av test --lowmem
av benchmark --lowmem --only hashing_throughput
```
