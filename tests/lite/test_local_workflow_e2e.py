"""The whole local workflow on a realistic ML project: add, commit, deduplication, diff, branches, a conflicting
merge, an interrupted restore, configuration, fsck and gc."""
from __future__ import annotations

import hashlib
import json
import random
import struct
import time

from .conftest import lite_process

MB = 1024 * 1024


def safetensors(tensors: dict[str, bytes]) -> bytes:
    header, offset = {}, 0
    for name, data in tensors.items():
        header[name] = {"dtype": "F32", "shape": [len(data) // 4], "data_offsets": [offset, offset + len(data)]}
        offset += len(data)
    head = json.dumps(header).encode()
    return struct.pack("<Q", len(head)) + head + b"".join(tensors.values())


def noise(seed: int, size: int) -> bytes:
    return random.Random(seed).randbytes(size)


def file_hashes(root) -> dict[str, str]:
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in root.rglob("*") if p.is_file() and ".av" not in p.relative_to(root).parts}


def commit(av, message, *extra):
    av("add", ".")
    return av.json("commit", "-m", message, *extra)["data"]["hash"]


def stored_bytes(repo) -> int:
    return sum(p.stat().st_size for p in (repo / ".av" / "objects").rglob("*") if p.is_file())


def test_the_whole_local_workflow(repo, av):
    for folder in ("src", "data", "checkpoints", "wandb", "__pycache__"):
        (repo / folder).mkdir()
    (repo / ".avignore").write_text("__pycache__/\n*.tmp\nwandb/\n")
    (repo / "src" / "train.py").write_text("lr = 1\n")
    (repo / "data" / "labels.csv").write_text("id,label\n1,cat\n")
    (repo / "data" / "shard.bin").write_bytes(noise(1, 50 * MB))
    tensors = {f"layer.{i}.weight": noise(100 + i, 1600 * 1024) for i in range(42)}
    (repo / "checkpoints" / "model.safetensors").write_bytes(safetensors(tensors))
    big = noise(2, 64 * MB)
    (repo / "checkpoints" / "optimizer.bin").write_bytes(big)
    for ignored in ("wandb/run.log", "__pycache__/x.pyc", "scratch.tmp"):
        (repo / ignored).write_text("noise")

    # 1. ignored paths stay out
    av("add", ".")
    expected = [".avignore", "checkpoints/model.safetensors", "checkpoints/optimizer.bin", "data/labels.csv",
                "data/shard.bin", "src/train.py"]
    assert sorted(av.json("status")["data"]["staged"]) == expected

    # 2. commit with a metric
    first = commit(av, "baseline", "--metric", "val_loss=0.5")
    assert av.json("stats")["ok"]
    before = stored_bytes(repo)

    # 3. two changed tensors and an appended megabyte store only what is new
    for name in ("layer.3.weight", "layer.17.weight"):
        tensors[name] = noise(999 + len(name) + int(name.split(".")[1]), 1600 * 1024)
    (repo / "checkpoints" / "model.safetensors").write_bytes(safetensors(tensors))
    (repo / "checkpoints" / "optimizer.bin").write_bytes(big + noise(3, MB))
    second = commit(av, "epoch 2", "--metric", "val_loss=0.4")
    added = stored_bytes(repo) - before
    assert added < 2 * 1600 * 1024 + MB + 8 * MB, added  # plus at most the one last chunk (8 MB maximum)

    # 4. the diff names the two tensors; the log carries the metrics
    diff = av.json("diff", first, second)["data"]
    rows = {row["path"]: row for row in diff["artifacts"]}
    assert sorted(t["name"] for t in rows["checkpoints/model.safetensors"]["tensors"]["changed"]) == [
        "layer.17.weight", "layer.3.weight"]
    assert rows["checkpoints/optimizer.bin"]["reused_bytes"] >= len(big) - 8 * MB  # all but the last old chunk
    metrics = [c["metrics"]["val_loss"] for c in av.json("log")["data"]["commits"]]
    assert [float(m) for m in metrics] == [0.4, 0.5]

    # 5. tags and branches
    av("tag", "best")
    av("branch", "exp")
    av("checkout", "exp")
    (repo / "src" / "train.py").write_text("lr = 3\n")
    (repo / "checkpoints" / "model.safetensors").write_bytes(safetensors({**tensors, "layer.0.weight": noise(7, MB)}))
    theirs = commit(av, "exp")
    av("checkout", "main")
    assert (repo / "src" / "train.py").read_text() == "lr = 1\n"

    # 6. a conflicting merge loses nothing
    (repo / "src" / "train.py").write_text("lr = 2\n")
    (repo / "checkpoints" / "model.safetensors").write_bytes(safetensors({**tensors, "layer.1.weight": noise(8, MB)}))
    ours = commit(av, "main")
    error = av.json("merge", "exp", code=14)["error"]
    assert error["data"]["conflicts"] == ["checkpoints/model.safetensors", "src/train.py"]
    assert (error["data"]["ours"], error["data"]["theirs"]) == (ours, theirs)
    av("merge", "--resolve", "src/train.py", "--theirs")
    av("merge", "--resolve", "checkpoints/model.safetensors", "--ours")
    av("merge", "--continue")
    restored = {}
    for source in (ours, theirs):
        av("restore", "--source", source, "checkpoints/model.safetensors", "src/train.py")
        restored[source] = file_hashes(repo)
    assert restored[ours] != restored[theirs] and (repo / "src" / "train.py").read_text() == "lr = 3\n"
    av("restore", "--source", "HEAD", "checkpoints/model.safetensors", "src/train.py")

    # 7. a checkout killed midway leaves every file either old or new
    new = file_hashes(repo)
    av("checkout", first)
    old = file_hashes(repo)
    av("checkout", "main")
    for delay in (0.25, 0.5):
        interrupted_checkout(repo, first, delay)
        for path, digest in file_hashes(repo).items():
            if not path.rsplit("/", 1)[-1].startswith(".av-restore-"):
                assert digest in (old.get(path), new.get(path)), path
        assert av.json("fsck")["ok"]
        av("checkout", "main", "--force")
        assert {p: h for p, h in file_hashes(repo).items() if ".av-restore-" not in p} == new

    # 8. configuration persists, and nothing reachable counts as garbage
    av("config", "25")
    assert json.loads((repo / ".av" / "config").read_text())["lfs_threshold_mb"] == 25
    assert av.json("fsck")["ok"]
    assert av.json("gc", "--local", "--dry-run", "--grace", "0d")["data"]["objects_removed"] == 0


def interrupted_checkout(repo, target, delay):
    """A real `av checkout` process, killed after `delay` seconds."""
    import os
    import subprocess
    import sys

    process = subprocess.Popen([sys.executable, "-m", "av_cli.main", "checkout", target, "--force"], cwd=repo,
                               env={**os.environ, "AV_NO_DAEMON": "1"}, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL)
    time.sleep(delay)
    process.kill()
    process.wait(timeout=30)


def test_the_local_workflow_in_a_lite_process(tmp_path):
    """The short form with AV Main's packages unimportable and the network refused."""
    for args in (("init", "--yes"), ("add", "."), ("commit", "-m", "one", "--metric", "a=1"), ("log",), ("fsck",),
                 ("gc", "--local", "--dry-run"), ("stats",)):
        if args[0] == "add":
            (tmp_path / "a.bin").write_bytes(noise(1, MB))
        done = lite_process(tmp_path, *args)
        assert done.returncode == 0, (args, done.stdout, done.stderr)
