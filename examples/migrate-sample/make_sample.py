"""Builds a tiny repository that looks like a Git LFS + DVC project, for trying the migration helper.

    python make_sample.py DIR [--unfetched]

DIR gets a Git LFS-tracked weights file, a DVC-tracked dataset (its `.dvc` stub plus the data), and some code. With
`--unfetched` the LFS file is left as the text pointer Git LFS stores until `git lfs pull` runs.
"""
import argparse
import hashlib
import random
from pathlib import Path

LFS_POINTER = "version https://git-lfs.github.com/spec/v1\noid sha256:{oid}\nsize {size}\n"


def build(root: Path, unfetched: bool = False) -> None:
    root.mkdir(parents=True, exist_ok=True)
    weights = random.Random(1).randbytes(256 * 1024)
    (root / ".gitattributes").write_text("*.bin filter=lfs diff=lfs merge=lfs -text\n", encoding="utf-8", newline="\n")
    if unfetched:
        pointer = LFS_POINTER.format(oid=hashlib.sha256(weights).hexdigest(), size=len(weights))
        (root / "model.bin").write_text(pointer, encoding="utf-8", newline="\n")
    else:
        (root / "model.bin").write_bytes(weights)
    (root / "data").mkdir(exist_ok=True)
    rows = "\n".join(f"{i},{random.Random(i).random():.6f}" for i in range(2000))
    (root / "data" / "train.csv").write_text(rows + "\n", encoding="utf-8", newline="\n")
    (root / "data.dvc").write_text("outs:\n- md5: 00000000000000000000000000000000\n  path: data\n", encoding="utf-8",
                                   newline="\n")
    (root / "train.py").write_text("print('train')\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("dir")
    ap.add_argument("--unfetched", action="store_true")
    a = ap.parse_args()
    build(Path(a.dir), a.unfetched)
