"""A run written by Sacred's file observer (read by test_adapter_localtrackers.py)."""
import os
import sys
import types
from importlib import metadata, resources


def pkg_resources_stand_in() -> types.ModuleType:
    """Sacred 0.8.7, its last release, imports `pkg_resources`, which setuptools no longer ships. Only what Sacred calls."""
    class Dist:
        def __init__(self, found) -> None:
            self.project_name, self.version, self._found = found.metadata["Name"], found.version, found

        def _get_metadata(self, name):
            return (self._found.read_text(name) or "").split()

    class WorkingSet(list):
        @property
        def by_key(self):
            return {dist.project_name.lower(): dist for dist in self}

    module = types.ModuleType("pkg_resources")
    module.working_set = WorkingSet(Dist(found) for found in metadata.distributions())
    module.resource_filename = lambda package, name: str(resources.files(package) / name)
    return module


try:
    import pkg_resources  # noqa: F401
except ImportError:
    sys.modules["pkg_resources"] = pkg_resources_stand_in()

from sacred import Experiment  # noqa: E402
from sacred.observers import FileStorageObserver  # noqa: E402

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
