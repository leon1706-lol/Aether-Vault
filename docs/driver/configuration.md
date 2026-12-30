# Configuration

`av driver configure` shows the values; `--profile NAME` picks a profile and `--set KEY=VALUE` changes single limits. They are
saved in `~/.aether-vault/driver/config.json` (`AV_DRIVER_HOME` moves the folder). Every value is checked before it is saved.

| Profile | Memory cache | Disk cache | Workers / requests | In flight | Fetch ahead |
|---|---|---|---|---|---|
| minimal | 64 MB | 2 GB | 2 / 4 | 32 MB | off |
| balanced (default) | 256 MB | 20 GB | 8 / 16 | 128 MB | 64 MB |
| performance | 2 GB | 200 GB | 32 / 64 | 1 GB | 512 MB |

`verify.limit` says how often already cached data may be re-checked: `always`, `session` (default, once per start), `stamp`
(trust size and date) or `tuned` (the fastest correct level; asks for confirmation). Data is always verified when it first arrives,
and a stamp is trusted for seven days at most. `cache.verify` asks for a level of its own; it never goes below the limit, and it
goes below once per start only when the limit is `stamp` or `tuned`. `av driver status` shows the level in force and who set it.

On a Linux file system with fs-verity, a cached file the kernel keeps unchanged is not hashed again after a restart, except
at `always`.

`io.use_for_cli` (off by default) lets plain `av fetch` and `av pull` use the Driver's transfer engine for what their own
faster paths leave; the repository setting `io_use_for_cli` does the same for one repository. Uploads always use the CLI's
own parallel upload: the setting changes downloads only.

With the `performance` profile, or `cache.hot_copies=true`, a layered file that a mount has served in full twice also gets one
contiguous verified copy, inside the cache budget; later reads come from it. Strict mounts and quiet mode make no copies.
Transfers that run at once are the smaller of `workers` and `requests`. From a registry that answers ranges, an object of 64 MiB or more arrives in 16 MiB ranges: four at once to start, one more while that is at least 5% faster, half as many after an error.

`av driver modules` lists the modules. `core`, `io` and `security` are required; `cache`, `data`, `fs`, `compute`, `accel`,
`container`, `peer` and `fabric` can each be off. Without `cache`, verified pieces live in a temporary folder that goes with
the mount.

## Portable processor kernels only

`AV_DRIVER_CPU=scalar` uses the portable kernels and one hashing thread instead of what tuning chose. Use it to rule the
fast kernels out when results look wrong.

A single choice can be set by hand with `av driver configure --set tune.NAME=VALUE`, and given back with `auto`:
`tune.hash_workers` (checking threads), `tune.ungroup` (`scalar`, `sse2`, `avx2`, `neon`), `tune.read_block` and `tune.gpu_chunk`
(bytes).

## Block checksums

The 1 MiB block checksums of large files are **on by default**: they come from the reads `av add` makes anyway and add a few
percent at most. With them, a part of a large file can be checked without downloading the rest. `av config --blocklists off`
turns them off for new commits of a repository; `AV_BLOCKLISTS` overrides it. Files committed without them are downloaded
whole before the first byte can be read.

## Environment variables

| Variable | Effect |
|---|---|
| `AV_DRIVER_HOME` | Where settings, cache and state live (default `~/.aether-vault/driver`) |
| `AV_DRIVER=off` | As if switched off |
| `AV_DRIVER_CPU=scalar` | Portable processor kernels only |
| `AV_DRIVER_CORE` | `auto`, `native` or `python`: which [core](architecture.md#compiled-core) serves mounts; wins over the `core` setting |
| `AV_DRIVER_FASTREAD=off` | Every mount read is answered by Python, not by the compiled read path |
| `AV_DRIVER_PASSTHROUGH=1` | Linux: the kernel reads whole cached files itself (as `fs.passthrough=true`) |
| `AV_DRIVER_GPU` | `off` loads on the processor; `cuda` or `hip` picks the backend; `auto` is the default |
| `AV_DRIVER_ADAPTER` | Filesystem adapter when `--adapter` is not given (`dokany`, `projfs`, `kernel`, `fuse3`) |
| `AV_DRIVER_LOG` | Log level of the runtime (`debug`, `info`, `warning`) |
| `AV_DRIVER_TRACE`, `AV_DRIVER_FAULT` | For tests: record steps for the model checker; make a named step fail |
| `AV_AGENT_TOKEN` | Identifies an agent (see `av driver agent create`) |

## Passthrough on Linux

`av driver configure --set fs.passthrough=true` (in Kubernetes: the chart value `node.passthrough`) lets the kernel read a
file itself once it is cached, verified and stored as one piece. It needs `CAP_SYS_ADMIN` (containers, the CSI plugin),
kernel 6.9, libfuse 3.17 and a cache on a plain disk: overlayfs under the cache is refused by the kernel. Without any of
these, files are read the ordinary way. It applies to read-only mounts without `--guarantee strict` or `verify=always`.

A file handed to the kernel stays readable until it is closed, like any open file, and the receipt lists it as handed out in
full. Files of many pieces (layered or chunked models) are not handed over.

