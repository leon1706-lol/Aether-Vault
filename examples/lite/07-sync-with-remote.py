"""Add a remote to an existing repository, push, and clone it somewhere else.

Usage: python 07-sync-with-remote.py FOLDER REGISTRY_URL
"""
import json
import os
import sys
from pathlib import Path

from _common import av, workdir

url = sys.argv[2] if len(sys.argv) > 2 else os.environ.get("AV_REMOTE_URL", "http://localhost:8000")
root = workdir()
Path("source").mkdir(exist_ok=True)
os.chdir("source")
av("init", "--yes")
Path("model.bin").write_bytes(b"weights to share " + os.urandom(4).hex().encode())
av("add", "model.bin")
av("commit", "-m", "made offline")
av("remote", "add", "origin", url)
av("push")
project = json.loads(Path(".av/config").read_text(encoding="utf-8"))["project_id"]
os.chdir(root)
av("clone", project, "copy", "--remote-url", url)
print("the clone holds:", Path("copy/model.bin").read_bytes().decode())
