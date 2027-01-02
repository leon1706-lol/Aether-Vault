#!/usr/bin/env python3
"""AV Lite of the last commit against v1.16.0, both built and measured on this machine: its wheel is at most 10% larger,
it needs the same packages, `av --help` lists no new command and `av` starts at most 3% slower. Exits 1 and names each
limit that does not hold. Needs the tag (a full clone) and the build packages of `requirements/ci/build.txt`.

    python scripts/lite_limits.py [--work DIR] [--rounds 25]
"""
from __future__ import annotations

import argparse
import io
import os
import subprocess
import sys
import sysconfig
import tarfile
import tempfile
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
#: (what to build, the version to build it as)
SIDES = {"old": ("v1.16.0", "1.16.0"), "new": ("HEAD", "1.17.0")}
SIZE_LIMIT, TIME_LIMIT = 1.10, 1.03
TIMED = (("--version",), ("--help",), ("status",), ("log",))


def run(command: list, cwd: Path, env: dict) -> str:
    done = subprocess.run([str(part) for part in command], cwd=str(cwd), env=env, capture_output=True, encoding="utf-8",
                          errors="replace", timeout=900)
    if done.returncode != 0:
        raise SystemExit(f"failed ({done.returncode}): {' '.join(map(str, command))}\n{done.stdout[-3000:]}{done.stderr[-3000:]}")
    return done.stdout


def requires_of(wheel: Path) -> list[str]:
    """The packages the wheel always needs (extras are asked for by name, so they are not counted)."""
    with zipfile.ZipFile(wheel) as archive:
        name = next(n for n in archive.namelist() if n.endswith(".dist-info/METADATA"))
        header = archive.read(name).decode("utf-8").replace("\r\n", "\n").split("\n\n", 1)[0]
    return sorted(line.partition(":")[2].strip() for line in header.splitlines()
                  if line.startswith("Requires-Dist:") and "extra ==" not in line)


def commands_in(help_text: str) -> list[str]:
    listed = help_text.split("Commands:", 1)[1]
    return sorted(line.split()[0] for line in listed.splitlines() if line.startswith("  ") and line[2:3].strip())


def judge(old: dict, new: dict) -> list[str]:
    """Each side: size in bytes, requires, commands and times in seconds by command."""
    problems = []
    if new["size"] > old["size"] * SIZE_LIMIT:
        problems.append(f"the wheel grew by {new['size'] / old['size'] - 1:.1%}, at most {SIZE_LIMIT - 1:.0%}")
    if new["requires"] != old["requires"]:
        problems.append(f"the required packages changed: {old['requires']} -> {new['requires']}")
    if added := sorted(set(new["commands"]) - set(old["commands"])):
        problems.append(f"`av --help` lists new commands: {', '.join(added)}")
    problems += [f"av {name} starts {new['times'][name] / old['times'][name] - 1:.1%} slower, at most {TIME_LIMIT - 1:.0%}"
                 for name in old["times"] if new["times"][name] > old["times"][name] * TIME_LIMIT]
    return problems


def fastest(sides: dict, args: tuple, rounds: int, env: dict, clock=time.perf_counter) -> dict[str, float]:
    """The fastest of `rounds` starts of each side, taken in turns. The fastest start is the one least disturbed."""
    best = {label: float("inf") for label in sides}
    for number in range(rounds + 1):  # the first round warms the file cache
        for label, side in sides.items():
            began = clock()
            run([side["av"], *args], side["work"], env)
            if number:
                best[label] = min(best[label], clock() - began)
    return best


def source_of(ref: str, into: Path) -> Path:
    archive = subprocess.run(["git", "archive", ref], cwd=ROOT, capture_output=True, check=True).stdout
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        tar.extractall(into, filter="data")
    return into


def environment(where: Path, env: dict) -> Path:
    """The python of a fresh environment that sees, behind its own, the packages installed here."""
    run([sys.executable, "-m", "venv", "--clear", "--without-pip", where], ROOT, env)
    python = where / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    site = Path(run([python, "-c", "import sysconfig; print(sysconfig.get_path('purelib'))"], where, env).strip())
    (site / "installed-here.pth").write_text(sysconfig.get_path("purelib") + "\n", encoding="utf-8")
    return python


def wheels(builder: Path, source: Path, version: str, out: Path, env: dict) -> tuple[Path, Path]:
    """(AV Lite, the plugin SDK it needs). `builder` is an environment of its own, because a build puts the native
    launcher it made into the builder's scripts, which would replace this environment's `av`."""
    for folder in (source, source / "packaging" / "aether-vault-plugin-sdk"):
        run([builder, "-m", "build", "--wheel", "--no-isolation", "--outdir", out, folder], source,
            {**env, "SETUPTOOLS_SCM_PRETEND_VERSION": version})
    (lite,), (sdk,) = out.glob("aether_vault_lite-*.whl"), out.glob("aether_vault_plugin_sdk-*.whl")
    return lite, sdk


def install(lite: Path, sdk: Path, where: Path, env: dict) -> Path:
    """The `av` of a fresh environment that has these two wheels and, behind them, the packages installed here."""
    python = environment(where, env)
    run([sys.executable, "-m", "pip", "--python", python, "install", "--no-deps", "--no-index", "--compile", lite, sdk], where, env)
    return python.parent / ("av.exe" if os.name == "nt" else "av")


def prepare(av: Path, work: Path, env: dict) -> None:
    """A repository with 200 files and a commit, whose remote nobody answers."""
    work.mkdir(parents=True)
    run([av, "init", "--mode", "local", "--yes", "--no-repl"], work, env)
    run([av, "remote", "set-url", "origin", "http://127.0.0.1:9"], work, env)
    for number in range(200):
        (work / f"f{number}.txt").write_text(str(number), encoding="utf-8")
    run([av, "add", "."], work, env)
    run([av, "commit", "-m", "first", "--no-upload"], work, env)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", type=Path, help="an empty folder to build in (default: a new temporary one)")
    parser.add_argument("--rounds", type=int, default=25)
    options = parser.parse_args(argv)
    top = (options.work or Path(tempfile.mkdtemp(prefix="lite-limits-"))).resolve()
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "AV_CLIENT_EDITION")}
    env.update(HOME=str(top / "home"), USERPROFILE=str(top / "home"), AV_NO_DAEMON="1")
    (top / "home").mkdir(parents=True, exist_ok=True)

    builder = environment(top / "builder", env)
    sides = {}
    for label, (ref, version) in SIDES.items():
        lite, sdk = wheels(builder, source_of(ref, top / f"source-{label}"), version, top / f"wheels-{label}", env)
        av = install(lite, sdk, top / f"env-{label}", env)
        work = top / f"repo-{label}"
        prepare(av, work, env)
        sides[label] = {"av": av, "work": work, "size": lite.stat().st_size, "requires": requires_of(lite),
                        "commands": commands_in(run([av, "--help"], work, env)), "times": {}}
    for args in TIMED:
        best = fastest(sides, args, options.rounds, env)
        if best["new"] > best["old"] * TIME_LIMIT:  # a busy machine is no finding: look longer before saying so
            again = fastest(sides, args, options.rounds * 4, env)
            best = {label: min(best[label], again[label]) for label in best}
        for label in sides:
            sides[label]["times"][" ".join(args)] = best[label]

    old, new = sides["old"], sides["new"]
    print(f"wheel: {old['size']} -> {new['size']} bytes ({new['size'] / old['size'] - 1:+.1%})")
    print(f"required packages: {len(new['requires'])}, commands in --help: {len(old['commands'])} -> {len(new['commands'])}")
    for name, seconds in old["times"].items():
        print(f"av {name}: {seconds * 1000:.1f} -> {new['times'][name] * 1000:.1f} ms ({new['times'][name] / seconds - 1:+.1%})")
    problems = judge(old, new)
    for problem in problems:
        print(f"limit: {problem}")
    return 1 if problems else 0


if __name__ == "__main__":  # pragma: no cover - exercised through main()
    sys.exit(main())
