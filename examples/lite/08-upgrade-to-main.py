"""Check that a repository needs no conversion for AV Main."""
from pathlib import Path

from _common import av, workdir

workdir()
av("init", "--yes")
Path("model.bin").write_bytes(b"weights")
av("add", "model.bin")
av("commit", "-m", "made with AV Lite")
av("edition")
av("upgrade", "check")
print("To add AV Main: av edition --set main")
