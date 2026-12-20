"""The same workflow from Python."""
from pathlib import Path

from av_sdk import Repo

from _common import workdir

root = workdir()
with Repo.init(root) as repo:
    Path("model.bin").write_bytes(b"weights")
    repo.add("model.bin")
    repo.commit("epoch 1", metrics={"val_loss": 0.031})
    for commit in repo.log(limit=5):
        print(commit["message"], commit.get("metrics"))
    print("sound:", repo.verify()["sound"])
