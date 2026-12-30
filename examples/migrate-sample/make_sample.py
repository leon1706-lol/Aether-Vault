"""Builds a tiny Git project with a Git LFS weights file and a DVC-tracked table, for trying `av migrate`.

    python make_sample.py DIR [--unfetched]

Only `git` is needed: the LFS object and the DVC cache are written the way the two tools lay them out. With `--unfetched`
the LFS object is left out, as in a clone before `git lfs fetch`.
"""
import argparse
import hashlib
import os
import random
import subprocess
from pathlib import Path

LFS_POINTER = "version https://git-lfs.github.com/spec/v1\noid sha256:{oid}\nsize {size}\n"


def _write(path: Path, content) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content.encode() if isinstance(content, str) else content)


def _git(root: Path, *args: str) -> None:
    env = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}
    subprocess.run(["git", "-C", str(root), "-c", "user.name=Sample", "-c", "user.email=sample@example.invalid",
                    "-c", "core.autocrlf=false", *args], env=env, check=True, capture_output=True)


def build(root: Path, unfetched: bool = False) -> None:
    root.mkdir(parents=True, exist_ok=True)
    _git(root, "init", "-q", "-b", "main")
    weights = random.Random(1).randbytes(256 * 1024)
    oid = hashlib.sha256(weights).hexdigest()
    _write(root / ".gitattributes", "*.bin filter=lfs diff=lfs merge=lfs -text\n")
    _write(root / "model.bin", LFS_POINTER.format(oid=oid, size=len(weights)))
    if not unfetched:
        _write(root / ".git" / "lfs" / "objects" / oid[:2] / oid[2:4] / oid, weights)
    rows = "".join(f"{i},{random.Random(i).random():.6f}\n" for i in range(2000)).encode()
    md5 = hashlib.md5(rows, usedforsecurity=False).hexdigest()
    _write(root / "data" / "train.csv", rows)
    _write(root / "data" / "train.csv.dvc", f"outs:\n- md5: {md5}\n  size: {len(rows)}\n  hash: md5\n  path: train.csv\n")
    _write(root / "data" / ".gitignore", "/train.csv\n")
    _write(root / ".dvc" / "config", "")
    _write(root / ".dvc" / ".gitignore", "/cache\n/tmp\n")
    _write(root / ".dvc" / "cache" / "files" / "md5" / md5[:2] / md5[2:], rows)
    _write(root / "train.py", "print('train')\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "weights, data and training code")
    _write(root / "train.py", "print('train again')\n")
    _git(root, "commit", "-qam", "change the training code")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("dir")
    ap.add_argument("--unfetched", action="store_true")
    a = ap.parse_args()
    build(Path(a.dir), a.unfetched)
