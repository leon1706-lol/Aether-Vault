"""Tag a good model, keep training, then go back to it."""
from pathlib import Path

from _common import av, workdir

workdir()
av("init", "--yes")
Path("model.bin").write_bytes(b"good weights")
av("add", "model.bin")
av("commit", "-m", "good")
av("tag", "create", "best")
Path("model.bin").write_bytes(b"worse weights")
av("add", "model.bin")
av("commit", "-m", "worse")
av("restore", "--source", "best", "model.bin")
print("model.bin now holds:", Path("model.bin").read_bytes().decode())
