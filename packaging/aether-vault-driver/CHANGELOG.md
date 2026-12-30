# AV Driver changelog

## 1.1.0 — 2026-12-28

- A memory-mapped mount index: the second mount of a version with 100,000 files is much faster.
- A compiled core (`av_driver._core`) for the file tree, read planning and mounted reads, with Python kept as fallback and
  checker (`AV_DRIVER_CORE`); adapters, the overlay and transfers stay in Python where measurements showed no gain.
- Direct reads into the caller's memory (`read_into`), checksum lists on by default, and whole downloads for files read through.
- `av fs commit --into` for overlays on a registry's project; a two-segment cache eviction.
- macOS mounts are tested in CI and required; desktop screen shows the running core and saved mount indexes.

## 1.0.0 — 2026-12-27

The first release.

- Mounts on Windows (Dokany, ProjFS), Linux (FUSE) and macOS (preview); overlay, write-back, data folders, difference and all-version folders.
- Verified shared cache, scheduler, resumable downloads, block-level reads of large files.
- Windows mounts tell Dokany that a slow read is still alive; the watchdog logs why it ends a runtime before doing so.
- A compiled read path (`av_driver._fastread`) answers reads of verified bytes on read-only mounts without Python
  (Dokany and FUSE); objects of a local repository are taken into the cache without a transfer.
- FUSE passthrough on Linux (`fs.passthrough`, off by default), for containers and Kubernetes.
- Safetensors, GGUF and checkpoint data access; CPU tuning; CUDA loading (HIP untested on real cards).
- Containers, a Kubernetes CSI driver, paired computers and a group cache.
- The runtime listens on a user-only Unix socket or an owner-only named pipe; no network port.
- Off switch, quiet mode, safe mode, self-repair and restore points.
- At a Windows logoff or shutdown the runtime unmounts tidily, and its log says why it stopped.
- Modules with one interface (version, capabilities, start, stop, health); write-back, data folders and the kernel path are off until enabled.
- `av driver benchmark` also reads parts of the data (patterns, one tensor, one archive member); `--plan-data` uses the large sizes.
- The AI-app layouts are checked weekly against huggingface_hub, Ollama and ComfyUI.
