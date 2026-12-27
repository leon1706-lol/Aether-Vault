"""Listing a folder that this test process itself serves. CPython lists a folder without letting go of the interpreter lock, so
the serving callbacks could not run until the filesystem driver gave the request up, 30 s later. Another program lists it."""
from __future__ import annotations

import json
import subprocess
import sys

_LIST = "import json, os, sys; print(json.dumps(sorted(os.listdir(sys.argv[1]))))"
_WALK = ("import json, os, sys; top = sys.argv[1]\n"
         "print(json.dumps([os.path.relpath(os.path.join(base, name), top).replace(os.sep, '/')"
         " for base, _d, names in os.walk(top) for name in names]))")


def _run(code: str, path: object) -> list[str]:
    done = subprocess.run([sys.executable, "-I", "-c", code, str(path)], capture_output=True, text=True, timeout=120, check=True)
    return json.loads(done.stdout)


def listdir(path: object) -> list[str]:
    return _run(_LIST, path)


def walk_files(path: object) -> list[str]:
    return _run(_WALK, path)
