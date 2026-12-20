"""Save two versions of a model file and look at the history."""
from pathlib import Path

from _common import av, workdir

workdir()
av("init", "--yes")
Path("model.bin").write_bytes(bytes(range(256)) * 1000)
av("add", "model.bin")
av("commit", "-m", "first model", "--metric", "val_loss=0.031")
Path("model.bin").write_bytes(bytes(range(256)) * 1100)
av("add", "model.bin")
av("commit", "-m", "more training", "--metric", "val_loss=0.027")
av("log")
