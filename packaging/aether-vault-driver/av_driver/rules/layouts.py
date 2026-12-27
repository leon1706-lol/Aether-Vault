"""Where each file of a version appears in the folder an AI app expects (Lean model: `DriverLayout`): every file once, no
two at the same place, nothing outside the folder."""
from __future__ import annotations

from collections.abc import Sequence

HUGGINGFACE, COMFYUI = "huggingface", "comfyui"
# folders ComfyUI knows; a file already under one keeps its place
COMFY_FOLDERS = ("checkpoints", "clip", "clip_vision", "controlnet", "diffusion_models", "embeddings", "loras", "text_encoders",
                 "unet", "upscale_models", "vae")
MODEL_ENDINGS = (".safetensors", ".ckpt", ".pt", ".pth", ".bin", ".gguf")


def safe(path: str) -> bool:
    return all(part not in ("", ".", "..") and "\\" not in part for part in path.split("/"))


def place(layout: str, path: str, repo: str, commit: str) -> str:
    """The target of one file; "" when the layout does not show it."""
    if layout == HUGGINGFACE:
        return f"hub/models--{repo}/snapshots/{commit}/{path}"
    parts = path.split("/")
    if parts[0] == "models" and len(parts) > 1:
        parts = parts[1:]
    if parts[0] in COMFY_FOLDERS and len(parts) > 1:
        return "models/" + "/".join(parts)
    if path.lower().endswith(MODEL_ENDINGS):
        return "models/checkpoints/" + "/".join(parts)
    return ""


def arrange(layout: str, paths: Sequence[str], repo: str, commit: str) -> tuple[list[tuple[str, str]], str]:
    """([(target, source)], "") or ([], why it cannot be shown): an unsafe name or two files at one place."""
    out: list[tuple[str, str]] = []
    taken: set[str] = set()
    for path in paths:
        target = place(layout, path, repo, commit)
        if not target:
            continue
        if not safe(path) or not safe(target):
            return [], f"'{path}' cannot be shown: the name would leave the folder"
        if target in taken:
            return [], f"two files would appear at '{target}'"
        taken.add(target)
        out.append((target, path))
    return out, ""
