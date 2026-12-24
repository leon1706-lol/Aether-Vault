# AV Driver benchmarks

Measured results only; a claim on any surface needs a row here. PC: Ryzen 9 9950X3D, 32 GB, RTX 5080 (driver 610.88), NVMe,
Windows 11. `av driver benchmark` (WP14) writes the full tables.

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
