"""AV Accelerator: verified data on graphics cards. A data path only: no GPU driver, scheduler or compute framework.

Everything here runs in the program's own process, in the same device context PyTorch uses, so an idle Driver holds no
graphics memory. Libraries are loaded at run time; without a usable card everything falls back to the processor."""
