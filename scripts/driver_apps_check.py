#!/usr/bin/env python3
"""Do the AI apps still read what `--layout` shows? Builds a tiny version, writes each layout out as a mount would show it,
and asks the app: huggingface_hub's cache scan, a real Ollama server in a container, and the folder names in ComfyUI's
source. Run weekly (driver-nightly.yml); `python scripts/driver_apps_check.py --apps huggingface,ollama,comfyui`."""
from __future__ import annotations

import argparse
import json
import os
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from av_driver.fs import layouts
from av_sdk import storage

COMFY_SOURCE = "https://raw.githubusercontent.com/comfyanonymous/ComfyUI/master/folder_paths.py"
OLLAMA_IMAGE = os.environ.get("AV_OLLAMA_IMAGE", "ollama/ollama:latest")


def tiny_gguf() -> bytes:
    def text(value: str) -> bytes:
        return struct.pack("<Q", len(value)) + value.encode()

    head = b"GGUF" + struct.pack("<IQQ", 3, 1, 1) + text("general.architecture") + struct.pack("<I", 8) + text("llama")
    head += text("blk.0.weight") + struct.pack("<IQIQ", 1, 32, 24, 0)
    return head + bytes(-len(head) % 32) + bytes(range(32))


def make_version(root: Path) -> storage.Snapshot:
    root.mkdir()
    header = json.dumps({"w": {"dtype": "U8", "shape": [8], "data_offsets": [0, 8]}}).encode()
    (root / "model.safetensors").write_bytes(struct.pack("<Q", len(header)) + header + bytes(8))
    (root / "model.gguf").write_bytes(tiny_gguf())
    (root / "config.json").write_text('{"model_type": "bert"}')
    (root / "checkpoints").mkdir()
    (root / "checkpoints" / "sd.safetensors").write_bytes((root / "model.safetensors").read_bytes())
    (root / "loras").mkdir()
    (root / "loras" / "style.safetensors").write_bytes((root / "model.safetensors").read_bytes())
    env = {**os.environ, "AV_NO_DAEMON": "1"}
    for args in (["init", "--mode", "local", "--yes", "--no-repl"], ["add", "."], ["commit", "-m", "models", "--no-upload"]):
        subprocess.run([sys.executable, "-m", "av_cli.main", *args], cwd=root, env=env, check=True, stdout=subprocess.DEVNULL,
                       stdin=subprocess.DEVNULL)
    return storage.open_repository(root).resolve("main")


def write_out(root: Path, snapshot: storage.Snapshot, layout: str, target: Path) -> layouts.Arranged:
    """The files a mount of this layout shows, as real files."""
    arranged = layouts.arrange(snapshot, layout, "org--tiny", str(target))
    repository = storage.open_repository(root)
    for path, entry in arranged.snapshot.files.items():
        out = target / path
        out.parent.mkdir(parents=True, exist_ok=True)
        with open(out, "wb") as handle:
            for piece in entry.pieces:
                made = arranged.made.get(piece.digest)
                handle.write(made) if made is not None else [handle.write(block) for block in repository.objects.read(piece.digest)]
    return arranged


def huggingface(folder: Path, snapshot: storage.Snapshot) -> str:
    import huggingface_hub

    folder = folder / "hub"  # the mount is used as HF_HOME
    repos = {repo.repo_id: repo for repo in huggingface_hub.scan_cache_dir(folder).repos}
    assert "org/tiny" in repos, f"the cache scan found {sorted(repos)}"
    found = huggingface_hub.try_to_load_from_cache("org/tiny", "config.json", cache_dir=folder)
    assert found and Path(found).read_text() == '{"model_type": "bert"}', f"config.json was not found: {found}"
    return f"huggingface_hub {huggingface_hub.__version__}"


def ollama(folder: Path, snapshot: storage.Snapshot) -> str:
    name = f"av-apps-check-{os.getpid()}"
    subprocess.run(["docker", "run", "-d", "--name", name, "--network", "none", "-v", f"{folder.resolve()}:/models",
                    "-e", "OLLAMA_MODELS=/models", "-e", "OLLAMA_NOPRUNE=1", OLLAMA_IMAGE], check=True, stdout=subprocess.DEVNULL)
    try:
        def ask(*args: str) -> subprocess.CompletedProcess:
            return subprocess.run(["docker", "exec", name, "ollama", *args], capture_output=True, text=True, check=False)

        listed = ask("list")
        for _ in range(60):  # the server needs a moment to listen
            if listed.returncode == 0:
                break
            time.sleep(1)
            listed = ask("list")
        assert "org--tiny" in listed.stdout, f"ollama list shows: {listed.stdout or listed.stderr}"
        shown = ask("show", "org--tiny")
        assert shown.returncode == 0 and "llama" in shown.stdout, f"ollama show: {shown.stdout}{shown.stderr}"
        return ask("--version").stdout.strip()
    finally:
        subprocess.run(["docker", "rm", "-f", name], check=False, stdout=subprocess.DEVNULL)


def comfyui(folder: Path, snapshot: storage.Snapshot) -> str:
    with urllib.request.urlopen(COMFY_SOURCE, timeout=60) as answer:  # read as text only, never run
        source = answer.read(2_000_000).decode("utf-8")
    config = (folder / "extra_model_paths.yaml").read_text(encoding="utf-8")
    keys = [line.split(":")[0].strip() for line in config.splitlines() if line.startswith("  ") and "base_path" not in line]
    assert keys, f"no folders in the configuration: {config}"
    unknown = [key for key in keys if f'folder_names_and_paths["{key}"]' not in source]
    assert not unknown, f"ComfyUI has no model folder called {unknown}"
    return f"ComfyUI folder_paths.py, folders {', '.join(keys)}"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apps", default="huggingface,ollama,comfyui")
    wanted = [a.strip() for a in parser.parse_args().apps.split(",") if a.strip()]
    checks = {"huggingface": huggingface, "ollama": ollama, "comfyui": comfyui}
    failed = 0
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as scratch:
        base = Path(scratch)
        snapshot = make_version(base / "repo")
        for app in wanted:
            folder = base / app
            try:
                write_out(base / "repo", snapshot, app, folder)
                print(f"{app}: reads the layout ({checks[app](folder, snapshot)})")
            except Exception as error:  # one app's change must not hide another's
                print(f"{app}: FAILED: {error}", file=sys.stderr)
                failed += 1
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
