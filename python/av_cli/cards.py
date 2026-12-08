"""Model and data cards (V1.8.0): a Markdown summary of a commit built only from what the vault
already records (metrics, tags, env snapshot, code pointer) plus a look inside the files."""
from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

MODEL_EXTS = (".safetensors", ".pt", ".pth", ".ckpt", ".bin", ".onnx", ".gguf", ".npz", ".h5", ".hdf5")
DATA_EXTS = (".parquet", ".feather", ".arrow", ".csv", ".npy", ".npz", ".h5", ".hdf5", ".nc", ".cgns", ".fits",
             ".vtk", ".vtu", ".vtp", ".safetensors")
UNIT_SUFFIX = "__unit"


def _human(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n} B"


def _inspect_file(repo_root: Path, rel: str, entry: dict, temp: Path) -> dict | None:
    """Array/row summary of one committed file, or None when no reader applies."""
    from .core import read_committed_to_temp
    from .sci import formats

    if formats.detect(rel) in (None, "notebook"):
        return None
    try:
        path = read_committed_to_temp(repo_root, rel, entry, temp)
        with formats.open_container(path) as box:
            elements = sum(a.size for a in box.arrays.values())
            dtypes = sorted({a.dtype for a in box.arrays.values()})
            return {"format": box.format, "arrays": len(box.arrays), "elements": elements, "dtypes": dtypes,
                    "rows": box.info.get("rows"),
                    "shapes": {n: list(a.shape) for n, a in list(box.arrays.items())[:8]}}
    except Exception as error:  # a card must still render when one file is unreadable
        return {"error": str(error)}


def build_card(repo_root: Path, kind: str, commit: dict, *, inspect: bool = True, max_inspect_mb: int = 256,
               max_files: int = 25) -> tuple[str, dict]:
    from .core import capture_code_pointer, load_env_snapshot

    exts = MODEL_EXTS if kind == "model" else DATA_EXTS
    tree = commit.get("tree") or {}
    files = sorted(p for p in tree if p.lower().endswith(exts)) or sorted(tree)
    shown = files[:max_files]
    summaries: dict[str, dict | None] = {}
    if inspect:
        temp = Path(tempfile.mkdtemp(prefix="av-card-"))
        try:
            for rel in shown:
                if (tree[rel].get("size") or 0) <= max_inspect_mb * 1024 * 1024:
                    summaries[rel] = _inspect_file(repo_root, rel, tree[rel], temp / "f")
                    shutil.rmtree(temp / "f", ignore_errors=True)
        finally:
            shutil.rmtree(temp, ignore_errors=True)

    metrics = commit.get("metrics") or {}
    snapshot = load_env_snapshot(repo_root)
    pins = (snapshot[1].get("pins") if snapshot else None) or {}
    pointer = capture_code_pointer(repo_root) or {}
    title = f"{'Model' if kind == 'model' else 'Data'} card — {str(commit.get('hash', ''))[:12]}"
    lines = [f"# {title}", "", f"- **Commit:** `{commit.get('hash', '')}`",
             f"- **Message:** {commit.get('message', '')}", f"- **Date:** {commit.get('timestamp', '')}",
             f"- **Author:** {commit.get('author', '')}"]
    if commit.get("tags"):
        lines.append("- **Tags:** " + ", ".join(f"`{t}`" for t in commit["tags"]))
    if commit.get("run_id"):
        lines.append(f"- **Run:** `{commit['run_id']}`")
    if commit.get("parents"):
        lines.append("- **Parent:** " + ", ".join(f"`{p[:12]}`" for p in commit["parents"]))

    shown_metrics = [(k, v) for k, v in metrics.items() if not k.endswith(UNIT_SUFFIX)]
    if shown_metrics:
        lines += ["", "## Metrics", "", "| metric | value |", "|---|---|"]
        for key, value in shown_metrics:
            unit = metrics.get(key + UNIT_SUFFIX)
            lines.append(f"| {key} | {value}{f' {unit}' if unit else ''} |")

    total = sum((tree[p].get("size") or 0) for p in tree)
    lines += ["", "## Files", "", f"{len(tree)} file(s), {_human(total)} in this commit"
              + (f"; showing the first {len(shown)} {'model' if kind == 'model' else 'data'} files." if len(files) > len(shown) else "."),
              "", "| file | size | contents |", "|---|---|---|"]
    for rel in shown:
        info = summaries.get(rel)
        if not info:
            content = "-"
        elif "error" in info:
            content = f"unreadable ({info['error']})"
        elif kind == "model":
            content = f"{info['format']}: {info['arrays']} tensors, {info['elements']:,} parameters ({', '.join(info['dtypes'])})"
        else:
            rows = f"{info['rows']:,} rows, " if info.get("rows") is not None else ""
            content = f"{info['format']}: {rows}{info['arrays']} column(s)/array(s), {info['elements']:,} values"
        lines.append(f"| `{rel}` | {_human(tree[rel].get('size') or 0)} | {content} |")

    if snapshot:
        lines += ["", "## Environment", "", f"- Python {snapshot[1].get('python', '?')} on {snapshot[1].get('platform', '?')}"]
        for name in ("torch", "numpy", "transformers", "lightning", "safetensors"):
            if name in pins:
                lines.append(f"- {name} {pins[name]}")
        lines.append(f"- Snapshot id: `{snapshot[0][:16]}`")
    if pointer.get("git_sha"):
        lines += ["", "## Code", "", f"- {pointer.get('git_remote') or 'local git'} @ `{str(pointer['git_sha'])[:12]}`"
                  + (" (uncommitted changes)" if pointer.get("dirty") else "")]
    lines += ["", "---", "Generated by `av card`; every value above is read from the vault, none is hand-written.", ""]
    data = {"kind": kind, "commit": commit.get("hash"), "files": len(tree), "files_listed": len(shown),
            "metrics": dict(shown_metrics), "inspected": {k: v for k, v in summaries.items() if v},
            "env_snapshot_id": snapshot[0] if snapshot else None}
    return "\n".join(lines), data
