"""The closed module is kept outside this repository until a lawyer has looked at it: nothing of it may appear here."""
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
NAME = "avfs_" + "full"  # not written out, so this file does not find itself


def test_nothing_of_the_closed_module_is_in_this_repository():
    listed = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                            capture_output=True, check=True).stdout.decode()
    for name in filter(None, listed.split("\0")):
        assert NAME not in name, name
        path = ROOT / name
        if name == "todo.md" or not path.is_file() or path.stat().st_size > 2_000_000:  # todo.md: the owner's own plan
            continue
        assert NAME.encode() not in path.read_bytes(), f"{name} names the closed module"
