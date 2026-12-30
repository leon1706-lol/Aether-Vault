# AV Driver benchmarks

Measured results only; a claim on any surface needs a row here. PC: Ryzen 9 9950X3D, 32 GB, RTX 5080 (driver 610.88), NVMe,
Windows 11. `av driver benchmark` (WP14) writes the full tables.

## Baseline before 1.1.0 (2026-12-27, checkout of 1.15.0, 10 runs)

Every later number of 1.1.0 is compared with this one. Nothing else ran beside it.

### Five ways of reading

AV Driver 1.0.0, Windows-11-10.0.26300-SP0, 10 runs, median ± median deviation, mixed order. "Empty cache" means the Driver's own caches; the operating system may still hold the files. Bytes are verified when they arrive; cached bytes are checked again: session set by default.

| Throughput, MB/s | many small files | one large file | safetensors file |
|---|---|---|---|
| Plain local files | 12.173 ± 0.386 | 4481.67 ± 106.892 | 4549.76 ± 106.248 |
| SDK | 9.553 ± 0.339 | 2662.86 ± 104.124 | 3773.24 ± 110.1 |
| Full download, then read | 1.125 ± 0.057 | 610.56 ± 11.059 | 581.246 ± 29.121 |
| Mount, empty cache | 0.667 ± 0.016 | 322.885 ± 8.631 | 557.317 ± 16.628 |
| Mount, warm cache | 1.178 ± 0.042 | 1361.41 ± 53.475 | 1594.81 ± 60.246 |

| Measure | Value |
|---|---|
| Time to mount | 378.055 ms ± 3.099 |
| First byte, plain local files | 0.15 ms ± 0.03 |
| First byte, mount, empty cache | 26.593 ms ± 14.932 |
| Random 4 KiB read, plain local files | 0.003 ms ± 0 |
| Random 4 KiB read, mount, warm cache | 0.068 ms ± 0.013 |
| Small files per second, 1 readers | 286.613 ± 4.553 |
| Small files per second, 4 readers | 777.448 ± 5.137 |
| Small files per second, 16 readers | 877.382 ± 14.972 |
| CPU seconds of the Driver per GB served, its starts included | 6.641 |
| Peak memory of the Driver, MB | 168.5 |
| Cache hit rate | 0.658 |
| Served to programs, MB | 121321 |
| Fetched from the source, MB | 61732.2 |
| `av version` with the Driver idle | 92.02 ms ± 0.968 |
| `av status` with the Driver idle | 148.701 ms ± 2.065 |

| Reading part of the data, empty cache | Seconds | Fetched, MB |
|---|---|---|
| sequential reading | 3.344 ± 0.023 | 1088.79 ± 0 |
| sequential reading, with the hint | 3.256 ± 0.018 | 1058.7 ± 0 |
| shard reading | 4.31 ± 0.011 | 1332.06 ± 14.959 |
| shard reading, with the hint | 4.077 ± 0.022 | 1345.98 ± 7.14 |
| random reading | 1.937 ± 0.015 | 843.255 ± 0 |
| random reading, with the hint | 1.933 ± 0.01 | 843.255 ± 0 |
| one tensor of the safetensors file | 0.061 ± 0 | 25.191 ± 0 |
| one member of the archive | 0.097 ± 0.003 | 1.049 ± 0 |
| shards after 5% changed, the first version cached | 1.908 ± 0.012 | 2.06 ± 0 |

### A registry over a narrow line (20 MB/s per connection, 3 runs)

| Case | Seconds | Fetched, MB |
|---|---|---|
| two tensors of sixteen, mounted | 0.688 | 12.6 |
| the whole safetensors file, mounted | 3.39 | 67.1 |
| one epoch of shards, no hint | 4.238 | 33.6 |
| one epoch of shards, shard hint | 4.007 | 33.6 |
| sequential read of the whole file, sequential hint | 1.015 | 71.3 |
| one shuffled epoch of items, no hint | 4.832 | 25.2 |
| the same, random pattern | 3.328 | 25.2 |
| one member of an archive | 0.088 | 1.1 |
| the whole archive | 2.224 | 34.1 |

### Mounting and memory (Dokany, a Driver folder of its own)

| Measure | Value |
|---|---|
| 100,000 files, first mount | 1.31 s |
| 100,000 files, later mounts, median of 9 | 0.88 s |
| Idle mount of 200 files, runtime and watchdog | 86.1 MB resident, 47.4 MB private |
| Idle mount of 100,000 files | 205.4 to 307.9 MB resident |

## Graphics card (2026-12-24, warm file cache, best of 5)

| What | Result | Used by default |
|---|---|---|
| 814 MiB safetensors, 300 tensors, to the RTX 5080 | AV Driver 86 ms (69 ms with 4 MiB buffers), `safetensors.torch.load_file` 275 ms | yes |
| Staging buffers of 4 / 16 / 64 MiB | no buffer size was 5% faster than 4 MiB beyond noise (10.7 GB/s) | 4 MiB |
| SHA-256 of 256 MiB in 1 MiB blocks | 16 processor threads 43 ms, card 160 ms | processor |
| Byte ungrouping of 256 MiB (stride 4) | AVX2/SSE2 one thread 4.0 GiB/s, card including the copy 38.6 GiB/s | processor: every byte is verified on the processor before it is handed over, so ungrouping on the card would mean copying back |
| Decompression on the card (nvCOMP) | not built in, for the same reason | processor |
| AMD (built-in Radeon of this processor) | loading is bit-identical; no hipRTC compiler on Windows here, so kernels run on the processor | loading only |

Not measured here: Apple MPS and Intel XPU (through PyTorch, preview), direct storage access (Linux with cuFile only).

## Switching versions on the card (2026-12-24, 800 MiB, 200 tensors, 10 of them changed)

| What | Time |
|---|---|
| Full load of one version | 431 ms |
| `session.switch()` to the other version (10 tensors loaded) | 37 ms (137 ms the first time) |

## Training pause while saving (2026-12-24, 800 MiB on the RTX 5080, three saves)

| How | Training waits | Committed after |
|---|---|---|
| `av_driver` saver (copy stays on the card) | 3 to 6 ms | 1.3 to 1.7 s |
| `torch.save` | 434 to 565 ms | not committed |
| `safetensors.torch.save_file` | 606 to 672 ms | not committed |

When the card has no room for a second copy the values go to pinned memory and the pause was 130 to 140 ms.

## Mounts (2026-12-24, quick data set: 200 files of 4 KiB, 32 MiB, 8 tensors of 2 MiB)

AV Driver 1.0.0, Windows-11-10.0.26300-SP0, 3 runs, median ± median deviation, mixed order, quick data set. "Empty cache" means the Driver's own caches; the operating system may still hold the files.

| Throughput, MB/s | many small files | one large file | safetensors file |
|---|---|---|---|
| Plain local files | 11.511 ± 0.291 | 4209.25 ± 109.157 | 3473.46 ± 38.754 |
| SDK | 9.053 ± 0.221 | 3486.83 ± 273.616 | 2539.79 ± 293.637 |
| Full download, then read | 1.782 ± 0.007 | 555.028 ± 11.191 | 472.539 ± 10.225 |
| Mount, empty cache | 0.327 ± 0.03 | 263.771 ± 0.402 | 205.012 ± 0.097 |
| Mount, warm cache | 4.138 ± 0.062 | 829.301 ± 21.364 | 778.021 ± 13.399 |

| Measure | Value |
|---|---|
| Time to mount | 663.646 ms ± 5.028 |
| First byte, plain local files | 0.174 ms ± 0.046 |
| First byte, mount, empty cache | 59.73 ms ± 28.111 |
| Random 4 KiB read, plain local files | 0.004 ms ± 0 |
| Random 4 KiB read, mount, warm cache | 0.215 ms ± 0.005 |
| Small files per second, 1 readers | 91.182 ± 0.458 |
| Small files per second, 4 readers | 1847.96 ± 3.344 |
| Small files per second, 16 readers | 1882.69 ± 39.285 |
| `av version` with the Driver idle | 118.637 ms ± 0.542 |
| `av status` with the Driver idle | 132.765 ms ± 3.18 |

Rounds so far, one large file through a warm mount: 376 MB/s with an index write on every read, 829 MB/s with the writes
batched. The goal of 50% of local speed on Windows is **not** reached (20%). Small files with one reader pay for the first
open of each file; the 4 and 16 reader rows run after it and are served by Windows' own cache.

Recently read pieces now stay open in the mount (same machine, quick data set, 3 runs, 2026-12-24): one large file with a warm cache 829 to 1,510 MB/s, the safetensors file 778 to 1,341 MB/s, a random 4 KiB read 0.215 to 0.046 ms. Plain local files read the large file at 4,414 MB/s, so the mount reaches about a third of that, below the plan's goal of half.

One 256 MiB file read in 1 MiB steps by another process, unbuffered, four times (2026-12-24, same machine):

| Adapter | MB/s |
|---|---|
| Dokany, first read | 206 |
| Dokany, warm | 1,087 to 1,125 |
| Dokany when the data costs nothing to produce (the ceiling of this adapter) | 1,988 to 2,130 |
| ProjFS | 3,823 to 3,886 |

Plain local files read at about 4,400 MB/s on this machine, so the goal of 50% for a Windows mount is out of reach through Dokany and met by ProjFS, at the price of a second copy on disk.

**Measured and not used:** memory-mapping cached pieces in the mount. Reading one 256 MiB file through the mount host in 64 KiB steps, mapped pieces gave 1,450 MB/s against 2,000 to 2,100 MB/s with plain reads: each newly mapped piece costs a page fault for every page.

## Mounts, full data set (2026-12-24: 5,000 files of 4 KiB, 1 GiB, 300 tensors of 8 MiB)

`av driver benchmark --runs 3`. Two 8-hour soak containers were running on the machine at the same time.

AV Driver 1.0.0, Windows-11-10.0.26300-SP0, 3 runs, median ± median deviation, mixed order. "Empty cache" means the Driver's own caches; the operating system may still hold the files.

| Throughput, MB/s | many small files | one large file | safetensors file |
|---|---|---|---|
| Plain local files | 6.975 ± 4.019 | 1676.36 ± 62.776 | 1667.43 ± 18.076 |
| SDK | 8.402 ± 0.569 | 1120.78 ± 505.516 | 3017.46 ± 153.496 |
| Full download, then read | 1.005 ± 0.028 | 509.152 ± 7.095 | 584.513 ± 0.467 |
| Mount, empty cache | 0.275 ± 0.001 | 182.005 ± 1.901 | 357.497 ± 1.135 |
| Mount, warm cache | 1.222 ± 0.041 | 660.908 ± 17.248 | 765.233 ± 12.419 |

| Measure | Value |
|---|---|
| Time to mount | 607.9 ms ± 12.793 |
| First byte, plain local files | 0.172 ms ± 0.01 |
| First byte, mount, empty cache | 45.529 ms ± 28.138 |
| Random 4 KiB read, plain local files | 0.191 ms ± 0.033 |
| Random 4 KiB read, mount, warm cache | 0.496 ms ± 0.036 |
| Small files per second, 1 readers | 65.728 ± 1.39 |
| Small files per second, 4 readers | 926.546 ± 3.838 |
| Small files per second, 16 readers | 1149.55 ± 3.805 |
| `av version` with the Driver idle | 110.702 ms ± 0.407 |
| `av status` with the Driver idle | 161.929 ms ± 0.608 |

One large file through a warm mount reads at 39% of local speed here (goal 50%, not reached). Many small files are the
weak case: a warm mount serves them at less than a fifth of local speed, and an empty cache at under a twenty-fifth.

## Mounts, plan-size data (2026-12-26: 100,000 files of 4 KiB, 8 GiB, 300 tensors of 20 MiB)

`av driver benchmark --plan-data --runs 3`. No soak or other benchmark of this phase ran alongside. The first run of this
table measured the warm random read and the single reader on an empty cache (Probleme #359); those four rows are from a
second run on the same kind of data. The Driver's log has no watchdog entry and no traceback.

AV Driver 1.0.0, Windows-11-10.0.26300-SP0, 3 runs, median ± median deviation, mixed order. "Empty cache" means the Driver's own caches; the operating system may still hold the files. Bytes are verified when they arrive; cached bytes are checked again: session set by default.

| Throughput, MB/s | many small files | one large file | safetensors file |
|---|---|---|---|
| Plain local files | 1.347 ± 0.039 | 1626.72 ± 154.799 | 1641.71 ± 50.809 |
| SDK | 11.408 ± 0.136 | 537.761 ± 131.991 | 1134.59 ± 121.436 |
| Full download, then read | 1.08 ± 0.006 | 463.959 ± 28.603 | 591.22 ± 32.555 |
| Mount, empty cache | 0.627 ± 0.002 | 344.218 ± 7.797 | 742.148 ± 24.239 |
| Mount, warm cache | 1.137 ± 0.01 | 1017.64 ± 42.043 | 1722.89 ± 97.237 |

| Measure | Value |
|---|---|
| Time to mount | 1240.9 ms ± 50.257 |
| First byte, plain local files | 0.145 ms ± 0.01 |
| First byte, mount, empty cache | 40.437 ms ± 21.306 |
| Random 4 KiB read, plain local files | 0.187 ms ± 0.013 |
| Random 4 KiB read, mount, warm cache | 0.725 ms ± 0.007 (measured again) |
| Small files per second, 1 readers | 277.722 ± 0.8 (measured again) |
| Small files per second, 4 readers | 839.38 ± 5.879 (measured again) |
| Small files per second, 16 readers | 1023.938 ± 6.922 (measured again) |
| CPU seconds of the Driver per GB served, its starts included | 26.545 |
| Peak memory of the Driver, MB | 747.5 |
| Cache hit rate | 0.624 |
| Served to programs, MB | 148689 |
| Fetched from the source, MB | 72097.1 |
| `av version` with the Driver idle | 87.479 ms ± 0.656 |
| `av status` with the Driver idle | 1049.16 ms ± 7.84 |

| Reading part of the data, empty cache | Seconds | Fetched, MB |
|---|---|---|
| sequential reading | 30.088 ± 4.837 | 8605.05 ± 2.687 |
| sequential reading, with the hint | 33.447 ± 9.062 | 8574.82 ± 0 |
| shard reading | 20.72 ± 3.329 | 5379.81 ± 17.577 |
| shard reading, with the hint | 15.379 ± 1.095 | 5254.63 ± 12.703 |
| random reading | 3.8 ± 0.027 | 1739.46 ± 0 |
| random reading, with the hint | 3.666 ± 0.038 | 1739.46 ± 0 |
| one tensor of the safetensors file | 0.121 ± 0.012 | 23.094 ± 0 |
| one member of the archive | 6.208 ± 0.009 | 1.049 ± 0 |
| shards after 5% changed, the first version cached | 8.283 ± 0.274 | 2.06 ± 0 |

Against the goals of the plan on this PC: a warm mount reads one large file at 63% of local speed and the safetensors file
at 105% (goal 50%, reached). Mounting 100,000 files takes 1.24 s (goal under 1 s, **not reached**). Many small files stay
the weak case. With an empty cache the large file reads at 21% of local speed. The sequential training hint made no
measurable difference; the shard hint saved about a quarter of the time.

## Mounts, plan-size data, one run on the release code (2026-12-27)

`av driver benchmark --plan-data --runs 1`: one run by the owner's decision instead of the plan's ten, so no row has a
spread. No soak or other test ran alongside; a test virtual machine and the local registry's containers were on, idle. Raw
numbers: `benchmarks/results/driver-plan-data-2026-12-27.json`.

AV Driver 1.0.0, Windows-11-10.0.26300-SP0, 1 runs, median ± median deviation, mixed order. "Empty cache" means the Driver's own caches; the operating system may still hold the files. Bytes are verified when they arrive; cached bytes are checked again: session set by default.

| Throughput, MB/s | many small files | one large file | safetensors file |
|---|---|---|---|
| Plain local files | 2.95 ± 0 | 1772 ± 0 | 1675.71 ± 0 |
| SDK | 9.019 ± 0 | 432.594 ± 0 | 1107.53 ± 0 |
| Full download, then read | 1.019 ± 0 | 320.961 ± 0 | 573.254 ± 0 |
| Mount, empty cache | 0.616 ± 0 | 330.54 ± 0 | 625.65 ± 0 |
| Mount, warm cache | 1.083 ± 0 | 684.147 ± 0 | 1781.7 ± 0 |

| Measure | Value |
|---|---|
| Time to mount | 1298.48 ms ± 58.695 |
| First byte, plain local files | 0.155 ms ± 0.009 |
| First byte, mount, empty cache | 53.979 ms ± 9.993 |
| Random 4 KiB read, plain local files | 0.185 ms ± 0 |
| Random 4 KiB read, mount, warm cache | 0.882 ms ± 0 |
| Small files per second, 1 readers | 271.76 ± 0 |
| Small files per second, 4 readers | 815.838 ± 0 |
| Small files per second, 16 readers | 986.726 ± 0 |
| CPU seconds of the Driver per GB served, its starts included | 28.041 |
| Peak memory of the Driver, MB | 748.7 |
| Cache hit rate | 0.586 |
| Served to programs, MB | 58972.2 |
| Fetched from the source, MB | 34690.4 |
| `av version` with the Driver idle | 102.524 ms ± 0 |
| `av status` with the Driver idle | 1197.43 ms ± 0 |

| Reading part of the data, empty cache | Seconds | Fetched, MB |
|---|---|---|
| sequential reading | 28.814 ± 0 | 8605.05 ± 0 |
| sequential reading, with the hint | 30.328 ± 0 | 8585.15 ± 0 |
| shard reading | 23.65 ± 0 | 5656.89 ± 0 |
| shard reading, with the hint | 19.226 ± 0 | 5121.76 ± 0 |
| random reading | 4.506 ± 0 | 1739.46 ± 0 |
| random reading, with the hint | 3.669 ± 0 | 1739.46 ± 0 |
| one tensor of the safetensors file | 0.144 ± 0 | 23.094 ± 0 |
| one member of the archive | 6.323 ± 0 | 1.049 ± 0 |
| shards after 5% changed, the first version cached | 8.589 ± 0 | 2.06 ± 0 |

Against the table above (3 runs, 2026-12-26): a warm mount read the large file at **39%** of local speed (684 MB/s; before
63%, so the goal of 50% was met then and not in this run) and the safetensors file at 106%. The mount's read path has not
changed since that table; the cause of the gap was not looked into. Mounting 100,000 files took 1.30 s (goal under 1 s,
not reached).

## Real use on a real repository (2026-12-26, Quant repository on this PC, Driver installed from the built wheels)

The latest version: 189 files, 38 MB, one PyTorch checkpoint. Read-only on the original; editing on a copy.

| Check | Result |
|---|---|
| Mount | 0.55 to 1.2 s |
| Every file against the commit | 189 compared, 0 wrong, 1.4 s |
| pandas, Parquet, checkpoint onto the RTX 5080 from the mount | all load |
| Write into the read-only mount | refused |
| Edit through an overlay, commit, remount (copy) | kept; `fsck` clean; none of the 206 earlier objects changed |
| Original repository | all 268 files under `.av` identical before and after |
| Idle mount, memory of runtime and watchdog | 78 MB (goal 60 MB, **not reached**) |
| Graphics memory with a mount | unchanged |
| The installed Driver's loader, 200 tensors (800 MiB) onto the card, best of 5 | 67 ms against 241 ms for `safetensors.torch.load_file`, bit for bit equal |

## A real ML task against a full download (2026-12-26, the Quant repository, 189 files, 38.4 MB)

A copy of it served by a stand-in registry on this PC (20 ms before each object, a set rate per connection), read through a
mount of the remote version with an empty cache. 3 runs, median; the mount's time includes mounting.

| Task | Files | 100 Mbit/s: s | 1 Gbit/s: s | Fetched, MB |
|---|---|---|---|---|
| Download the whole version, then read it | 189 | 8.57 | 5.89 | 38.4 |
| Load the newest model (checkpoint and its folder) through the mount | 8 | 0.99 | 0.95 | 0.7 |
| Evaluate it (model folder and its score tables) through the mount | 11 | 1.65 | 1.12 | 7.5 |

This meets the plan's acceptance: a real workload that is faster and transfers clearly less than a full download. It holds
for tasks that read part of a version; reading all of it through a mount is not faster.

## Several programs at once, and copies to the card (2026-12-26, this PC; a kernel-module soak ran alongside some)

Separate processes read the same 2.4 GB safetensors file, each all of it (MB/s together):

| Programs | Plain local files | Warm Dokany mount |
|---|---|---|
| 1 | 4,046 | 1,764 |
| 4 | 11,816 | 4,398 |
| 8 | 16,284 | 5,934 |

RAM to RTX 5080: 22.0 GB/s from pageable memory, 57.8 GB/s from pinned memory. Mounting 100,000 files again: median
949 ms of 5 (1,206, 983, 924, 934, 949); in the plan-size run, after writing 30 GiB, 1.24 s. The goal of under 1 s is met
on a quiet machine only.

## Direct read API and the FUSE ceiling (2026-12-26, this PC)

One 1 GiB file read in 1 MiB steps with warm caches, 5 runs, median.

| Read | MB/s |
|---|---|
| The local file | 4,649 |
| The direct API (`av://`, no mount) | 3,182 (68% of local; goal 90%, **not reached**) |
| The direct API before Probleme #363 | 46 |

The ceiling of a FUSE mount here, measured with a throwaway filesystem whose bytes cost nothing (Linux container, kernel
6.18.58 WSL2, `dd` with 1 MiB direct reads): 5.9 to 6.3 GB/s.

## Ordinary programs on a mount (2026-12-26, this PC, Dokany)

A read-only mount of a scratch repository with the installed Driver. All passed: `robocopy`, `cmd` copy, `certutil`,
`findstr`, `tar.exe`, PowerShell `Expand-Archive`, image decoding, the Explorer shell listing, running a Python script
from the mount, a Microsoft Defender scan, 7-Zip 26.06 (extract, and pack the whole mount), a refused write, and every
file unchanged afterwards. **Not tried:** windows of Notepad, VS Code, image and video viewers, and Windows Search.

The same on a ProjFS mount (2026-12-27): `robocopy`, `cmd` copy, `certutil`, `findstr`, `tar.exe`, `Expand-Archive`,
image decoding, the Explorer shell listing, a Python script, pandas, a Defender scan and 7-Zip all worked; writing and
deleting were refused and every file was unchanged.

## Memory mapping (tried, not used)

On a 512 MiB local file, 9 runs each, on this PC: hashing through `mmap` took 429 ms against 349 ms with plain 1 MiB reads;
20,000 random 64 KiB reads took 181 ms mapped against 306 ms with seek and read, about 6 microseconds per read, which the
cache's own bookkeeping per read outweighs. The Driver therefore reads files and does not map them.

**Checked again 2026-12-25:** reads of pages that are already mapped are far faster (4 KiB on Windows 15 GB/s against
0.37 GB/s), but the mount-host result above, where each new page faults, is what a program sees. Unchanged.

## Raw limits of this PC (2026-12-25, `av driver hardware --tune`)

Ryzen 9 9950X3D, RTX 5080, PCIe 5.0 x16, Windows 11. These are the ceilings the paths above are compared with.

| What | Measured |
|---|---|
| SHA-256, one thread (SHA-NI) | 2.5 GB/s |
| SHA-256, 8 / 32 threads | 5.0 / 5.2 GB/s |
| Byte-ungrouping, scalar / SSE2 | 0.68 / 4.4 GB/s |
| Disk read, 64 KiB requests (page cache) | 2.2 GB/s |

## Data folders against rclone (2026-12-25, Linux container on this PC)

One 1 GiB file and 2,000 files of 4 KiB in a local folder, mounted read-only; "again" is the median of three repeats.
rclone 1.60.1 with `--vfs-cache-mode full`. One run per tool, so read the gaps, not the last digit.

| Read | Direct | AV before | AV now | rclone |
|---|---|---|---|---|
| Large file, first (MB/s) | 12,592 | 77 | 240 | 378 |
| Large file, again (MB/s) | 22,593 | 227 | 23,314 | 1,086 |
| Small files, first (per second) | 102,982 | 43 | 674 | 798 |
| Small files, again (per second) | 122,558 | 1,392 | 2,080 | 1,420 |

"Before" read a whole 4 MiB block for every request, synchronised the index on every write and did not keep the kernel's
page cache. The first read of a large file is still slower than rclone's: each block is hashed when it arrives, when it is
stored and once more for the whole file. JuiceFS and Alluxio are in the table below.

### With JuiceFS and Alluxio (2026-12-25)

Same data and the same reads (`dd` for the large file, `cat` for the small ones), one run per tool, "again" the median of three.
JuiceFS 1.2.3 (its own image, SQLite metadata, local object storage) and Alluxio 2.9.4 (its own image, in-memory worker) each ran
in one container. Three soak tests ran on the machine, so compare within this table only.

| Read | Direct | AV | JuiceFS | Alluxio |
|---|---|---|---|---|
| Large file, first (MB/s) | 10,894 | 177 | 1,174 | 637 |
| Large file, again (MB/s) | | 23,376 | 24,522 | 1,639 |
| Small files, first (per second) | 59,503 | 558 | 1,621 | 137 |
| Small files, again (per second) | | 1,625 | 3,323 | 324 |

AV is behind both on the first read of a large file and behind JuiceFS on small files. It hashes every byte before serving it and
once more for the whole file; the other two check less. JuiceFS was filled by copying into it first, which AV does not need: it
reads the folder as it is.

## Learned loading (2026-12-25, this PC)

48 tensors of 256 KiB read in a fixed shuffled order with 10 ms of work each, from a stand-in registry at 1 Gbit/s and 20 ms delay, empty cache every run
(`tests/driver/performance/test_learned_gain.py -s`). First run 2.12 s, second 2.13 s, third (two runs learned) 0.59 s. It stays.

## Compiled read path (2026-12-25)

Same desktop. One 256 MiB file of a local repository through a mount, read by another process, unbuffered; median of four
warm reads. "Python" is the same build with `AV_DRIVER_FASTREAD=off`.

| Dokany, warm, MB/s | compiled | Python |
|---|---|---|
| 64 KiB blocks | 1,855 | 940 |
| 1 MiB blocks | 1,600 | 1,480 |

The mount stays below plain local files (about 4,400 MB/s): what is left is Dokany's own transfer.

On Linux (container, FUSE, 512 MiB, warm Driver cache, cold page cache of the mount) three runs each gave 184, 221 and
223 MB/s compiled against 184, 188 and 191 MB/s in Python: that read was bound by hydration, not by the read callback.

**First read of a local repository.** Objects are no longer copied through the transfer engine and synced one by one:
measured on the mount host, 109 to 740 MB/s on Linux (hard link, one hash) and about 220 to 235 MB/s on Windows, where
each open of a new file is scanned.

## FUSE passthrough (2026-12-25)

Same desktop, privileged container, kernel 6.18, one 512 MiB file, 1 MiB reads, three runs. A minimal filesystem, not the
Driver: it shows what handing a file to the kernel changes.

| Backing file on | answered by Python, MB/s | passthrough, MB/s | the file itself, MB/s |
|---|---|---|---|
| tmpfs | 1,928-1,964 | 9,216-14,406 | about 14,000 |
| ext4 volume | 1,725-1,737 | 37,000-40,800 (page cache) | about 2,300 |
| overlayfs | 1,726-1,771 | refused (ELOOP), ordinary way | about 2,200 |


## Windows filter (2026-12-27, virtual machine on this PC, Driver Verifier on)

One 1 GiB file of a local repository, read front to back in 1 MiB steps through a ProjFS `--guarantee complete` mount,
3 runs each, median ± median deviation, MB/s. Only the gap counts: the machine is virtual and checked by the verifier.

| | First read after mounting | Second read |
|---|---|---|
| Without `avfltr` | 744 ± 6 | 3968 ± 81 |
| With `avfltr` | 4032 ± 23 | 4028 ± 10 |

The filter removes the cost of the first read (ProjFS otherwise writes its own copy first). It stays unreleased: it has no
signature.

## Cost of checksum lists (2026-12-25)

`av add` of one 256 MiB safetensors file, median of 12 runs, 9950X3D: 0.431 s without lists, 0.485 s with (**+12.6%**; 18% before the
blocks were hashed alongside staging). `av commit`: no difference. The limit was 5%, so lists stay **off by default**
(`av config --blocklists on`). Chunked files (`.pt`, `.bin`) get no list.

## GPU tests by system (2026-12-25, RTX 5080)

| Where | Result |
|---|---|
| Windows, with PyTorch | 33 of 33 pass, including one shared copy used by two programs |
| Linux container (`--gpus all`, WSL2), without PyTorch | 28 pass; skipped: PyTorch cases, AMD, and sharing (`cuIpcOpenMemHandle_v2` is refused under WSL) |

## A remote over a narrow line (2026-12-25, Windows, this PC)

`python scripts/driver_bench_scenarios.py --runs 3`: a stand-in registry sends at 20 MB/s per connection; every case starts
with an empty cache. Two 8-hour soaks of the kernel modules and one of the Driver ran on the machine at the same time.

| Case | Seconds | Fetched, MB |
|---|---|---|
| Two tensors of sixteen, mounted | 2.58 | 16.8 |
| The whole safetensors file, mounted | 4.52 | 67.1 |
| One epoch of 8 shards with 0.3 s work each, no hint | 7.57 | 33.6 |
| The same with `--pattern shard` | 5.40 | 33.6 |
| One member of a 32 MiB archive (checksum lists on) | 0.21 | 1.1 |
| The whole archive | 5.57 | 33.8 |

Reading some layers of a model is the case that is clearly better than a full download here: a quarter of the data and 1.8
times faster. The member of an archive needs checksum lists, which were off by default when this was measured.

## Limited memory (2026-12-25)

The full data set (a 1 GiB file, 2.4 GiB of safetensors, 5,000 small files) in a Linux container capped at 768 MB without swap,
2 runs. 21.7 GB were served, the Driver peaked at 90 MB, and nothing was killed for lack of memory. Three soak tests ran on the
same machine, so these throughput figures are not comparable with the other tables: large file cold 274 MB/s against 229 MB/s for
full download then read, safetensors 398 against 357.

## Cache fabric with 1 to 5 nodes (2026-12-25, this PC, `scripts/driver_bench_fabric.py`)

16 objects of 4 MiB; every node a process of its own, reached over loopback with TLS; the registry sends 100 MB/s. Each pass
is read by a node that has not read yet. One run, with soak tests running on the machine, so only the registry traffic is a
firm result: a real network between nodes will be slower than loopback.

| Nodes | First node, from the registry, s | Another node, s (registry MB) | A third after one died, s (registry MB) |
|---|---|---|---|
| 1 | 0.96 | - | - |
| 2 | 1.20 | 0.15 (0) | - |
| 3 | 1.54 | 0.29 (0) | 0.63 (0) |
| 4 | 1.63 | 0.40 (0) | 0.70 (0) |
| 5 | 1.70 | 0.48 (0) | 0.74 (0) |

## Write-back (2026-12-25, this PC, Dokany)

Written into a write-back mount and waited for until the registry had it. The registry is the test suite's, in the same
process, so no network is in these times. One run, with soak tests running on the machine.

| Written | Into a plain folder | Into the write-back mount | On the registry |
|---|---|---|---|
| 200 files of 64 KiB | 0.05 s | 1.50 s | 3.96 s |
| one file of 64 MiB | 0.05 s | 0.08 s | 0.81 s |

Many small files are slow to write through the mount (about 7 ms each); one large file is not.

## Slow networks (2026-12-26, `scripts/driver_bench_scenarios.py --mbps N --delay-ms 20`, 3 runs)

A stand-in registry on this PC that sends at most N MB/s per connection and waits 20 ms before each object. No soak ran
alongside. The shuffled-epoch rows count the bytes the registry was asked for, the others what the runtime fetched.

| Case | 100 Mbit/s: s | 1 Gbit/s: s | Fetched, MB |
|---|---|---|---|
| two tensors of sixteen, mounted | 1.502 | 0.308 | 16.8 |
| the whole safetensors file, mounted | 2.685 | 0.567 | 71.3 |
| one epoch of shards, no hint | 5.391 | 3.008 | 33.6 |
| one epoch of shards, shard hint | 3.234 | 2.537 | 33.6 |
| sequential read of the whole file, sequential hint | 1.589 | 0.403 | 67.1 |
| one shuffled epoch of items, no hint | 6.558 | 4.93 | 25.2 |
| the same, random pattern | 3.385 | 3.325 | 25.2 |
| one member of an archive | 0.157 | 0.085 | 1.1 |
| the whole archive | 3.906 | 1.507 | 33.8 |

## Linux mount (2026-12-25, container on this PC, full data set, 5 runs, under load)

| Throughput, MB/s | one large file (1 GiB) | safetensors file (2.4 GiB) |
|---|---|---|
| Plain local files | 1477 ± 378 | 1512 ± 539 |
| Mount, empty cache | 259 ± 16 | 352 ± 44 |
| Mount, warm cache | 9697 ± 5924 | 7117 ± 6609 |

The goal of 70% of local speed is met by a warm mount (served from the kernel's page cache) and not by a cold one. The
spread is large because the soaks used the same disk. Time to mount 323 ms; 16 readers 1707 small files per second.

The sequential training hint took 52 s against 4 s in this run, which was a defect (Probleme #352): every read re-marked
every passed piece. After the fix a cold 1 GiB read on Windows takes 3.4 to 3.6 s with the hint (10 to 10.5 s before).

## `av` with the Driver installed and hidden (2026-12-25, Windows, 20 alternated runs, ms, median ± median deviation)

| Command | Driver installed | Driver hidden from Python |
|---|---|---|
| `av status` | 126.5 ± 1.9 | 125.7 ± 1.5 |
| `av --version` | 115.1 ± 2.3 | 116.1 ± 0.9 |

No measurable change: the differences are inside the spread.

## Batched asynchronous reads (tried, not used) (2026-12-25, Linux container, 1 GiB, best of 5)

| Read | 128 KiB: pread | 128 KiB: io_uring | 1 MiB: pread | 1 MiB: io_uring |
|---|---|---|---|---|
| From the page cache, MB/s | 15,772 | 7,639 | 16,478 | 11,321 |
| Around the page cache (O_DIRECT), MB/s | 220 | 1,722 | 1,131 | 1,737 |

The Driver serves verified files through the page cache, where plain `pread` is 1.4 to 2 times faster, so `io_uring`
stays out. It would only pay for reads that go around the cache, which the Driver does not do.

Windows IoRing (2026-12-26, one 1 GiB file read front to back) does not beat plain `ReadFile` either, so it stays out too:

| Read, MB/s | 128 KiB: ReadFile | 128 KiB: IoRing | 1 MiB: ReadFile | 1 MiB: IoRing |
|---|---|---|---|---|
| From the page cache | 9,933 | 9,014 | 10,956 | 10,150 |
| Around the page cache | 624 | 617 | 1,828 | 1,822 |

## Mounting 100,000 files (2026-12-25, this PC, Dokany, under load)

| Round | Mount, median of 5 | What changed |
|---|---|---|
| 1 | 1,740 ms | |
| 2 | 1,095 ms | path and name checks without a loop over every character; no garbage collection while the tree is built |

The goal of under 1 s is not reached under this load. No file content is read while mounting.

## Candidates of the speed programme (state on 2026-12-27)

| Candidate | State | Why |
|---|---|---|
| Compiled read path, without extra copies | used | see "Compiled read path" |
| Larger buffers and requests | 4 MiB to the card, 64 KiB from disk | larger ones were not 5% faster |
| `io_uring`, Windows IoRing | not used | not faster for reads from the page cache |
| Memory-mapped cached pieces | not used | slower through the mount |
| Checksums of many pieces on several cores | used | 8 threads 4.9 GB/s, one 2.5 GB/s |
| HTTP connection reuse; objects from 64 MiB fetched in parallel 16 MiB ranges | built in | not measured on its own |
| Checking large files block by block | built in, off by default | `av add` 12.6% slower, over the 5% limit |
| SIMD byte reordering | used | 3.8 GB/s against 0.7 |
| Checksums and decoding on the graphics card | not used | the processor is faster, or the data would be copied back |
| NUMA-local buffers | not built | this PC has one node, so a gain could not be measured |
| Snapshot index as a compact memory-mapped file | built in (2026-12-28) | second mount of 100,000 files 0.05 s instead of 0.90 s, see "Mount index" |

## Sharing a mounted version with containers on Docker Desktop (2026-12-27, this PC)

`av driver container run` on an `alpine:3` image: helper mode (with the `aether-vault-csi:1.15.0` image) and automatic mode
both showed the files with the committed content, a write was refused, and no container or volume was left behind. `bind`
mode is refused on Windows, as it needs a Linux host.

**Checked again on the release code (2026-12-27):** the live graphics card tests passed, 33 of 33, and
`av driver hardware --tune` chose as in "Raw limits of this PC" (checksums 8 threads 4.9 GB/s, one 2.5 GB/s; staging buffer
4 MiB, 10.7 GB/s).

## Mount index (2026-12-28, this PC, Dokany, 10 runs, median, with and without the index alternated)

| Files | First mount, s | Second mount, s | Listing every name, s | Idle private memory, MB |
|---|---|---|---|---|
| 1,000 | 0.376 / 0.369 | 0.034 / 0.031 | 0.002 / 0.004 | 48 / 49 |
| 100,000 | 1.150 / 1.164 | 0.052 / 0.900 | 0.168 / 0.401 | 169 / 212 |
| 1,000,000 | 9.82 / 9.81 | 0.22 / 11.06 | 8.6 / 11.2 | 1,221 / 1,648 |

Each cell is "with index / without". The 1,000-file row was taken before the writer was delayed, which changes nothing at
that size. Listing and memory come from the first run of each size.

**Decision: kept.** The limits were: a second mount of 100,000 files under 1 s, and a first mount at most 5% slower. The first
measurement failed the second limit (1.31 to 1.41 s against 1.15 s): the background writer held Python's lock while the mount
call was still answering. It now starts a second after the mount, or at once when the mount is taken down.

At 1,000,000 files a listing is only 1.3 times faster, not the 2 times seen at smaller sizes: most of that time is the walking
program and Windows itself.

## Cache eviction, one list against two segments (2026-12-28, `scripts/driver_eviction_traces.py`)

Share of reads answered from the cache on replayed access patterns, with the rule of Driver 1.0 and the new one.

| Pattern | One list | Two segments |
|---|---|---|
| Training epochs | 43.7% | 43.7% |
| Layer loads | 84.5% | 84.5% |
| One large scan | 30.6% | 30.6% |
| Working set that moves | 21.5% | 22.8% |

**Decision: kept.** No pattern does worse, and one does better. These are built patterns, not recordings from a user's machine.


## Where the data path spends its time (2026-12-28, this PC, `AV_DRIVER_CORE=native`)

Sampled with py-spy while a program read a mount in a loop (eight cases), then per part with small scripts. What cost time
for no reason was removed first; what is left decides which parts move to C++.

| Cost found | Where | Change |
|---|---|---|
| The reading program looked up at every read (12% of a warm large read) | `fs/programs.py`, `fs/nativehost.py` | Once per open file |
| `safemode.json` read at every read (5%, 14% for archive members) | `core/safemode.py` | Looked at four times a second, read when it changed |
| Served ranges rebuilt at every read (40% of random reads) | `rules/receipt.py` | Merged by bisection, in place |
| Every piece position searched at every read | `fs/readahead.py` | Bisection over kept offsets |
| The compiled path armed only pieces already read | `fs/fastpath.py` | Cached pieces up to 32 MiB ahead too |
| A data folder's whole file rehashed after every block; a block hashed twice | `lake/blocks.py` | Hashed once in order; a block fetched again is checked by itself |
| An archive folder built with a linear search per name | `fs/archives.py` | A set per folder |
| A piece the engine had hashed was hashed again by the cache | `io/engine.py`, `cache/store.py` | Hashed once (first read of a local repository: 374 to 550 MB/s) |
| A large download hashed only after all ranges, its file first stretched to size (Windows writes that as zeros) | `io/engine.py` | Hashed while arriving, never stretched (registry download: 520 to 940 MB/s) |

`av driver benchmark`, 10 runs, medians, before and after the first six rows:

| Measure | Before | After |
|---|---|---|
| Mount, warm cache, large file, MB/s | 1361 | 2228 |
| Mount, empty cache, large file, MB/s | 323 | 416 |
| Random 4 KiB, warm, ms | 0.068 | 0.015 |
| Small files per second, 1 / 16 readers | 287 / 877 | 351 / 1369 |
| One archive member, empty cache, s | 0.097 | 0.029 |
| Peak memory, MB | 168 | 120 |

Measured and **not** used:

- Stage B1 (transfer in C++) for large objects: after the two changes above the Driver receives 1 GiB from a server on
  this PC in 0.7 to 0.85 s and has hashed it at 1.0 to 1.2 s, so hashing decides (940 MB/s; `av`'s own native downloader,
  one stream, 1.0 to 1.2 GB/s). Faster receiving would not shorten that.
- `aether_core.hash_and_copy` instead of Python's copy-and-hash: 985 against 1269 MB/s for a 1 GiB file.
- Stage 3c (namespace, journal, copy-up in C++): writing 300 files and 64 MiB into an overlay kept the Driver busy 2.8 s of
  15 s, almost all in `open`, `fsync` and `stat`; applying journal records in Python was 3%. A port would leave the calls.

### The other C++ stages, decided on these numbers (2026-12-28)

A C++ stage can only shorten the time the Driver itself is busy. Share of busy time while one program read a warm mount
in a loop: many small files about 8% (1.6 to 2.0 s of 19 s; the rest is Dokany, the Windows kernel and the virus scanner),
random 4 KiB about 28% (3.7 s of 13 s), one large file about 7%.

| Stage | Decision | Why |
|---|---|---|
| B1 transfer, B2 request plan | Not built | Above: hashing decides on large files; one small file waits for its own request |
| B3 small objects | Stays in Python | Read-ahead already asks the registry for small objects in batches |
| B4 cache table | Not built | SQLite was 12% of busy time in random reads, so at most 3% of the elapsed time |
| B5 publish | Done in Python | One hash per object now (engine or local copy) |
| B6 data folders | Done in Python | One hash per block; what is left is reading, writing and renaming files |
| B7 ranges, archives | Stays in Python | One member of a large archive takes 0.03 s against a goal of 1 s |
| B8 read-ahead | Stays in Python | 3% of busy time after the piece search was fixed |

Goals of WP3B that this data set can show, after the changes: random 4 KiB warm 0.015 ms (goal 0.35, met), one archive
member 0.03 s (goal 1 s, met), peak memory 120 MB (goal 400, met), large registry download about 940 MB/s (goal 700,
met). Missed: small files per second warm, one reader, 351 (goal 800) and many small files from an empty cache
0.75 MB/s (goal 3), both waiting outside the Driver; first byte from an empty cache 25 ms (goal 20); large file from an
empty mount of a local repository 416 MB/s in the run above (goal 700; about 550 after the single hash, measured without
the mount). CPU seconds per GB served 5.9 on this small data set (the goal of 3 was set on the large one).

### Direct reads again (2026-12-28, same method: 1 GiB in 1 MiB steps, warm, 5 runs)

Planning no longer walks all of a file's pieces at every read, and a piece's right is asked about once a minute, not at
every read: 2,980 to 3,290 MB/s of 4,480 to 4,780 local (62 to 73%, from 64%; goal 90%, **not reached**). What is left is
opening and reading 398 piece files where the plain file is one, and one more copy where a read crosses two pieces.

### Idle memory of a mount (2026-12-28, 200 files, read-only, venv)

Runtime 48 MB and watchdog 14 MB resident, 62 MB together (41 MB private), from 78 MB; goal 60 MB, **not reached**. A venv
adds two 6 MB launcher stubs that an installed Driver does not have. Peers and the cache fabric (certificates and TLS)
are imported only where they apply. The largest import left that could go is `click` (4.6 MB), which arrives with the error
classes `av` shares; changing AV Lite for 2 MB was not worth it. The memory of a running benchmark is held to +15% by
`scripts/driver_bench_compare.py`.

## Checksum lists during `av add` (2026-12-28, 9950X3D, NVMe, 11 runs, median)

The lists were hashed from a second read of the file and cost 6 to 18%. They now come from the reads staging makes anyway.

| File | Size | Lists off | Lists on | Added |
|---|---|---|---|---|
| Plain file | 32 MiB | 0.169 s | 0.171 s | 0.9% |
| Plain file | 256 MiB | 0.305 s | 0.314 s | 3.2% |
| Plain file | 2 GiB | 1.485 s | 1.508 s | 1.6% (15 runs; 23.9% in a second set of 11, fastest runs 1.444 and 1.482 s) |
| safetensors | 32 MiB | 0.150 s | 0.152 s | 1.4% |
| safetensors | 256 MiB | 0.417 s | 0.422 s | 1.3% |
| safetensors | 2 GiB | 2.329 s | 2.386 s | 2.5% |

At most 5% was the condition for turning them on by default, and they are on. The 2 GiB plain file is the case where the
disk's write-back makes medians move by more than the difference measured. Plain large files also stage faster than before,
with or without lists (2 GiB from about 2.35 s to 1.48 s): they were read once to hash and again to copy.

First 64 KiB from the middle of a 2 GiB layer, direct read from a local repository into an empty cache, 3 runs: **0.01 s**
with lists (0.07 s on the first), **1.69 s** without, since the whole layer has to be copied and checked first.

## Preparing batches on the card (2026-12-28, RTX 5080, `python -m av_driver.bench.preparation`, 10 runs, median)

64 images of 3x224x224, 16-bit to normalised 32-bit, then one convolution; 40 batches.

| Way | Images per second |
|---|---|
| Prepared on the processor, then copied | 17,057 |
| Prepared on the card | 64,431 |
| `DataLoader` (pinned), prepared on the card | 65,922 |
| `DeviceLoader` (prefetch 2), prepared on the card | 58,628 |

Preparing on the card is 3.8 times faster. `DeviceLoader` is **not faster than a plain `DataLoader`** here (11% slower): the
batches already lie in memory, so there is nothing to fetch ahead. Its reason to exist is the byte budget and datasets that
are slow to produce, neither of which this measures.

## Why Windows mount numbers moved between days (2026-12-28, 1 GiB file, 1 MiB reads, 10 runs each, median and range)

| Power plan | Local file, MB/s | Mount, first read after mounting | Mount, read again |
|---|---|---|---|
| High performance | 4,318 (1,518 to 4,417) | 868 (313 to 881) | 2,000 (1,763 to 2,045) |
| Balanced | 4,348 (4,126 to 4,448) | 865 (856 to 872) | 2,007 (1,963 to 2,055) |

- The power plan makes no difference.
- Repeated reads are steady within a few percent. The low ends are the first run of the series, when the Windows file cache
  did not yet hold the cached pieces: that run reads at about a third of the speed. A single-run figure taken then and one
  taken later differ as much as the 39% and 63% seen before. The cause is the file cache, not the Driver.
- A warm mount reads at **46%** of the local file (goal 50%, **not reached**). The first read after mounting costs more
  because every piece is hashed once before it is served.
- With the virus scanner excluding the folders: **not measured**, since that needs administrator rights and changes how the
  computer is protected.

### Reading into the caller's memory (2026-12-28, 1 GiB, 1 MiB steps, warm, 10 runs, median and range)

| What | MB/s |
|---|---|
| Local file, `readinto` | 11,237 (10,799 to 11,343) |
| Direct read, `Version.read_into` | 8,595 (7,281 to 9,196) |
| Local file, `read` (a new object per read) | about 4,400 to 4,800 |
| Direct read, `Version.read` | about 3,000 to 3,300 |

The cost of a read was mostly the new object. Reading into the caller's memory is about twice as fast as reading a local
file with `read`. Compared like with like, the direct read reaches **76%** of a local file (goal 90%, **not reached**): a file of
398 pieces is 398 files to open, and each read asks the database whether this reader may still have the piece.

## The first read on Windows and the virus scan of new files (2026-12-28, read and SHA-256, 5 runs, median)

| Files | Write | First read of the new files | Second read |
|---|---|---|---|
| 398 of 2.7 MB | 3,415 MB/s | **689 MB/s** | 1,816 MB/s |
| 4 of 268 MB | 1,444 MB/s | 1,734 MB/s | 1,774 MB/s |

Each new file is scanned when it is first opened: with many new files that halves the rate or worse, with a few large ones it
does not show. A first read from a local repository writes one new cache file per piece, which is why it stays far under the
rate of later reads. Who wants it faster may exclude the Driver's cache folder from real-time scanning (an administrator's
decision, `docs/driver/limitations.md`); the Driver never changes scanner settings.

## Data folders against rclone and JuiceFS, again (2026-12-28, Linux container on this PC, 3 runs, median)

Same data and reads as above (one 1 GiB file with `dd`, 2,000 files of 4 KiB with `cat`), rclone 1.60.1 full cache mode,
JuiceFS 1.2.3 with SQLite metadata and file storage. Recent blocks now stay open, which took the first read of the large file
from 219 to 328 MB/s.

| Read | Direct | AV | rclone | JuiceFS | Alluxio |
|---|---|---|---|---|---|
| Large file, first (MB/s) | 20,457 | 328 (was 219) | 473 | 2,164 | 686 |
| Large file, again (MB/s) | 21,356 | 23,230 | 1,115 | 20,229 | 2,046 |
| Small files, first (per second) | 43,769 | 684 | 863 | 1,606 | 182 |
| Small files, again (per second) | 55,199 | 1,871 | 1,407 | 3,613 | 396 |

Goals **not reached**: large file first read 500 MB/s (328), small files 1,600 per second (684). Alluxio 2.9.4 ran in its own image with a 4 GB memory tier.
Why: the kernel asks for 128 KiB at a time (it cannot be raised without administrator rights), and every request passes
through Python and the index; a block is checked twice (itself and the whole file) before and while it is served, and every
small file is a fetch, a hash, a cache entry and an index row of its own. rclone and JuiceFS check less.

**Not tuned by the tuning jobs:** transfer window, batch size and thread count. The jobs (`av_driver/tune/`) measure this
computer alone (hashing, decompression, disk reads, graphics buffers), and these three depend on the line to the registry,
which no job has to measure against. They keep their configured values (`workers`, `requests`, `inflight_mb`).

## Direct storage to the graphics card, compatibility mode (2026-12-28, this PC)

Linux container (WSL2), RTX 5080, PyTorch cu128, kvikio-cu12, one 2 GiB safetensors file of eight tensors, 10 loads each.
**Compatibility mode:** WSL2 has no `nvidia-fs`, so kvikio goes through processor memory; this is not true GPUDirect Storage.

| Load | Warm file cache | Cold file cache (dropped before each load) |
|---|---|---|
| `load_safetensors` (the normal path) | 11,381 MB/s (9,466 to 11,575) | 2,117 MB/s (1,968 to 2,141) |
| `accel.direct.load` | 15,232 MB/s (14,352 to 15,478) | 1,806 MB/s (1,681 to 2,235) |

Direct reads are faster when the file is already cached and no faster from the virtual disk. **Not tried:** true GPUDirect
Storage (needs bare Linux with `nvidia-fs`) and AMD `hipFile` (no AMD add-in card; its kernels are compiled on the machine,
the tests that need no card pass).

## Linux kernel module against FUSE (2026-12-28, this PC)

QEMU with KVM inside Docker (WSL2), Debian kernel 6.12, 4 processors, 3 GB, virtual disk; one 256 MiB file and 2,000 files of
4 KiB; 10 runs, median. Cold means the file cache was dropped before every run. Reproduce: `AVFS_SPEED_RUNS=10` with
`packaging/aether-vault-kmod/tests/vm/adapter.sh`.

| Read | Module | FUSE | Plain file |
|---|---|---|---|
| Sequential, cold (MB/s) | 721 | 381 | 4,563 |
| Sequential, warm (MB/s) | 27,120 | 28,050 | 29,967 |
| Random 4 KiB, cold (thousand reads/s) | 5.9 | 2.0 | 8.2 |
| Random 4 KiB, warm (thousand reads/s) | 869 | 807 | 919 |
| Memory-mapped, cold (MB/s) | 383 | 281 | 1,449 |
| Memory-mapped, warm (MB/s) | 15,067 | 15,122 | 16,624 |
| Small files, cold (thousand files/s) | 5.8 | 2.1 | 5.9 |
| Small files, warm (thousand files/s) | 101 | 4.4 | 106 |

The module is 1.4 to 2.9 times faster than FUSE when the data is not cached and 23 times faster for small files already
cached; large cached reads are the same. Its cold sequential and mapped reads stay well below the plain file's, in part
because the copies are checked by fs-verity as they are read and the plain files are not.
