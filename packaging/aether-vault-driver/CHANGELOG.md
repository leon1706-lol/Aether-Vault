# AV Driver changelog

## 1.0.0 (unreleased)

The first release.

- Mounts on Windows (Dokany, ProjFS), Linux (FUSE) and macOS (preview); overlay, write-back, data folders, difference and all-version folders.
- Verified shared cache, scheduler, resumable downloads, block-level reads of large files.
- Safetensors, GGUF and checkpoint data access; CPU tuning; CUDA loading (HIP untested on real cards).
- Containers, a Kubernetes CSI driver, paired computers and a group cache.
- Off switch, quiet mode, safe mode, self-repair and restore points.
