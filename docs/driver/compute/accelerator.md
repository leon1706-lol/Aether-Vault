# Graphics cards

`av driver enable accel`. A data path only: verified bytes go into graphics memory, with several readers filling page-locked
buffers while earlier ones are copied.

| Backend | State |
|---|---|
| NVIDIA CUDA | Own code against the driver library; no PyTorch or toolkit needed |
| AMD HIP | Implemented, **not tested on an AMD card** |
| Apple, Intel | Through PyTorch tensors, preview |
| None | The processor path |

Details: [models on the GPU](../gpu-models.md).
