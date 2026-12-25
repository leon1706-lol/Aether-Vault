# Graphics cards

`av driver enable accel`. A data path only: verified bytes go into graphics memory, with several readers filling page-locked
buffers while earlier ones are copied.

| Backend | State |
|---|---|
| NVIDIA CUDA | Own code against the driver library; no PyTorch or toolkit needed |
| AMD HIP | Loading run on a Ryzen built-in Radeon (Windows); **no add-in card, kernels not run** |
| Apple, Intel | Through PyTorch tensors, preview |
| None | The processor path |

Details: [models on the GPU](../gpu-models.md).

## Straight from the disk (Linux, opt-in)

`av_driver.accel.direct.load(path, device)` reads a plain local safetensors file into graphics memory without the detour
through processor memory: NVIDIA through `kvikio` (cuFile), AMD through ROCm's `libhipfile`, which AMD calls an early
preview. Neither library is shipped or required, and the AMD path has only been run against a stand-in library, never on a
card. When it cannot be used, the file is loaded the normal way with a warning. Mounted or committed versions always take
the verified path.
