"""python sealed_job.py REPO COMMIT COMMAND...

Seals COMMIT of REPO into job.json, runs COMMAND against exactly those files, checks the receipt and frees the protected
space. Exits with the command's exit code, or with av's own when a check fails."""
from __future__ import annotations

import subprocess
import sys


def av(*args: str) -> int:
    return subprocess.run([sys.executable, "-m", "av_cli.main", "driver", "job", *args]).returncode


def main(repo: str, commit: str, command: list[str], bundle: str = "job.json") -> int:
    failed = av("seal", "--repo", repo, "--ref", commit, "-o", bundle, "--days", "1")
    if failed:
        return failed
    try:
        code = av("run", bundle, "--", *command)
        return av("verify", bundle, "--repo", repo) or code
    finally:
        av("release", bundle)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2], sys.argv[3:]))
