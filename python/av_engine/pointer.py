import os
import re
import stat
from pathlib import Path

_HASH_RE = re.compile(r'^[a-f0-9]{64}$')


def create_pointer(file_path: Path, sha256_hash: str, file_size: int) -> str:
    if not _HASH_RE.match(sha256_hash):
        raise ValueError(f"Invalid SHA256 hash: {sha256_hash}")
    if file_size < 0:
        raise ValueError(f"Invalid file size: {file_size}")
    if '\n' in str(file_path.name):
        raise ValueError(f"Invalid filename (contains newline): {file_path.name}")
    return f"version aether-vault-pointer v1\nhash-sha256 {sha256_hash}\nsize {file_size}\noriginal-path {file_path.name}\n"

def parse_pointer(content: str) -> dict | None:
    lines = [ln.rstrip('\r') for ln in content.strip().split('\n')]
    if not lines or not lines[0].startswith("version aether-vault-pointer"):
        return None
    res: dict = {"version": lines[0].split()[-1]}
    for line in lines[1:]:
        parts = line.split(' ', 1)
        if len(parts) == 2:
            key, val = parts[0], parts[1]
            if key == "hash-sha256":
                res["hash"] = val
            elif key == "size":
                try:
                    res["size"] = int(val)
                except ValueError:
                    return None
            elif key == "original-path":
                res["original_path"] = val
    if "hash" not in res or "size" not in res:
        return None
    if res["size"] < 0 or not _HASH_RE.match(res["hash"]):
        return None
    return res

_POINTER_MAGIC = b"version aether-vault-pointer"


def is_pointer_file(file_path: Path) -> bool:
    # Read only the fixed-length magic prefix in *binary* mode. The previous text-mode
    # readline() could read an unbounded amount of a large binary artifact that happened to
    # contain no early newline, and would also decode-fail on arbitrary bytes. This is called
    # for every file during `av add`, so it must be cheap and safe on multi-GB inputs.
    try:
        st = os.stat(file_path)
        if not stat.S_ISREG(st.st_mode) or st.st_size < len(_POINTER_MAGIC):
            return False
        with open(file_path, 'rb') as f:
            return f.read(len(_POINTER_MAGIC)) == _POINTER_MAGIC
    except Exception:
        return False

def get_pointer_path(original_path: Path) -> Path:
    return original_path.with_name(original_path.name + ".av-pointer")
