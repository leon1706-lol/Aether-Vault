"""python ci_job.py REPO COMMIT COMMAND...

Mounts exactly COMMIT of REPO in a temporary folder, runs COMMAND inside it, prints what was read (the receipt) and takes the
mount down, also when the command fails. Exits with the command's exit code."""
from __future__ import annotations

import json
import subprocess
import sys

import av_driver
from av_driver import api


def main(repo: str, commit: str, command: list[str]) -> int:
    with av_driver.Driver.open() as driver:
        folder = driver.fs.mount(av_driver.Mount(repo=repo, ref=commit))
        code = subprocess.run(command, cwd=folder).returncode
        receipt = api.receipt(folder)
        print(json.dumps({"commit": receipt["commit"], "read": sorted(f["path"] for f in receipt["files"])}))
        driver.fs.unmount(folder)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2], sys.argv[3:]))
