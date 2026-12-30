"""A run written by Sacred's file observer (read by test_adapter_localtrackers.py)."""
import os
import sys

from sacred import Experiment
from sacred.observers import FileStorageObserver

os.makedirs(sys.argv[1], exist_ok=True)
os.chdir(sys.argv[1])
experiment = Experiment("toy", save_git_info=False, interactive=True)
experiment.observers.append(FileStorageObserver("."))
experiment.add_config({"lr": 0.1, "net": {"depth": 2}})


@experiment.main
def train(_run):
    for step in range(3):
        _run.log_scalar("train.loss", 1.0 / (step + 1), step)
    with open("out.txt", "w") as out:
        out.write("x")
    _run.add_artifact("out.txt")


experiment.run()
