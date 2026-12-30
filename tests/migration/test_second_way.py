"""The second check of a migration reads Git LFS objects and DVC's cache from the disk itself."""
import hashlib
import json
import subprocess

from av_integrations.migration import verifier


def git(root, *args):
    subprocess.run(["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                   check=True, capture_output=True)


def committed(root, files):
    git(root, "init", "-q")
    for name, content in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(content)
    git(root, "add", "-A")
    git(root, "commit", "-qm", "one")


def put(folder, name, content):
    (folder / name[:2]).mkdir(parents=True, exist_ok=True)
    (folder / name[:2] / name[2:]).write_bytes(content)


def pointer(oid):
    return f"version https://git-lfs.github.com/spec/v1\noid sha256:{oid}\nsize 7\n".encode()


def text(read, path):
    found = read("HEAD", path)
    if found is None:
        return None
    with found:
        return found.read()


def test_an_lfs_pointer_is_followed_to_the_object_on_disk(tmp_path):
    oid = hashlib.sha256(b"weights").hexdigest()
    committed(tmp_path, {"model.bin": pointer(oid), "broken.bin": b"version https://git-lfs.github.com/spec/v1\n"})
    read, how = verifier.second_way("git", str(tmp_path))
    assert how == "read with git cat-file"
    assert text(read, "model.bin") is None and text(read, "broken.bin") is None
    put(tmp_path / ".git" / "lfs" / "objects" / oid[:2], oid[2:], b"weights")
    held = tmp_path / ".git" / "lfs" / "objects" / oid[:2] / oid[2:4]
    held.mkdir(parents=True, exist_ok=True)
    (held / oid).write_bytes(b"weights")
    assert text(read, "model.bin") == b"weights"


def test_dvc_data_is_read_from_the_cache_by_dvcs_own_hashes(tmp_path):
    one, inner, staged = (hashlib.md5(x).hexdigest() for x in (b"one", b"inner", b"staged"))
    listing = json.dumps([{"md5": inner, "relpath": "deep/b.bin"}]).encode()
    folder = hashlib.md5(listing).hexdigest() + ".dir"
    committed(tmp_path, {
        "data/a.bin.dvc": f"outs:\n- md5: {one}\n  size: 3\n  path: a.bin\n".encode(),
        "data/set.dvc": f"outs:\n- md5: {folder}\n  path: set\n".encode(),
        "dvc.lock": f"schema: '2.0'\nstages:\n  train:\n    outs:\n    - path: model.pkl\n      hash: md5\n"
                    f"      md5: {staged}\n".encode(),
        "notes.txt": b"kept by git"})
    read, how = verifier.second_way("dvc", str(tmp_path))
    assert how.endswith("DVC cache") and text(read, "notes.txt") == b"kept by git"
    assert text(read, "data/a.bin") is None and text(read, "data/set/deep/b.bin") is None  # nothing cached yet
    cache = tmp_path / ".dvc" / "cache" / "files" / "md5"
    put(cache, one, b"one")
    put(cache, folder, listing)
    put(cache, inner, b"inner")
    put(tmp_path / ".dvc" / "cache", staged, b"staged")  # the older layout
    assert text(read, "data/a.bin") == b"one" and text(read, "data/set/deep/b.bin") == b"inner"
    assert text(read, "model.pkl") == b"staged"
    assert text(read, "data/set/gone") is None and text(read, "data/a.bin/x") is None and text(read, "nowhere") is None


def test_a_dvc_listing_cannot_name_a_file_outside_the_cache(tmp_path):
    bad = json.dumps([{"md5": "../../../notes.txt", "relpath": "a"}]).encode()
    broken = b"not a list"
    names = [hashlib.md5(x).hexdigest() + ".dir" for x in (bad, broken)]
    committed(tmp_path, {"one.dvc": f"outs:\n- md5: {names[0]}\n  path: one\n".encode(),
                         "two.dvc": f"outs:\n- md5: {names[1]}\n  path: two\n".encode(), "notes.txt": b"private"})
    for name, content in zip(names, (bad, broken)):
        put(tmp_path / ".dvc" / "cache" / "files" / "md5", name, content)
    read, _ = verifier.second_way("dvc", str(tmp_path))
    assert text(read, "one/a") is None and text(read, "two/a") is None
