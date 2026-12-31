"""Compiles the hash-locked CI requirement files in requirements/ci/ with `uv pip compile`.

    python scripts/compile_requirements.py           # rewrite every lock file
    python scripts/compile_requirements.py --check   # exit 1 when a lock file is missing or stale

CI installs with `pip install --require-hashes -r requirements/ci/<profile>.txt` followed by
`pip install --no-deps --no-build-isolation -e . -e packaging/aether-vault`, so nothing resolves against an index at
job time. Locks are universal (all platforms, Python >= 3.11). `requirements/lock/` holds the published locks of the
two editions. Rerun this script after any change to pyproject.toml or packaging/aether-vault/deps.json.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "requirements" / "ci"
LOCKS = ROOT / "requirements" / "lock"
FLAT = ROOT / "requirements.txt"
META_DEPS = ROOT / "packaging" / "aether-vault" / "deps.json"

# Profiles that resolve AV Lite alone (no Main dependencies).
LITE_ONLY = ("lite", "lock-lite", "csi", "kmod")

# profile -> (extras of pyproject.toml or packaging/aether-vault/deps.json, extra requirements)
# What AV Driver needs on top of AV Lite (it is not on the index, so its requirements are named here).
_FUSE = ("mfusepy>=3.1,<4; sys_platform != 'win32'",)
_CONTAINER = ("grpcio>=1.60", "protobuf>=4.25")
# What the Driver's integrations are tested with, so that none of them is skipped where coverage is measured.
_INTEGRATIONS = ("torch>=2.9", "safetensors>=0.4", "fsspec>=2024.2", "datasets>=3", "webdataset>=0.2")

PROFILES: dict[str, tuple[tuple[str, ...] | None, tuple[str, ...]]] = {
    "build": ((), ("setuptools>=70.1", "setuptools-scm>=8", "pybind11>=3.0.0", "wheel")),
    "runtime": ((), ()),
    "lite": ((), ()),
    "lite-test": ((), ("pytest>=7.4.0", "pytest-cov>=4.1.0", "hypothesis>=6.100")),
    "lock-lite": ((), ()),
    "lock-main": ((), _FUSE),
    "docs": ((), (f"-r {(ROOT / 'requirements' / 'docs.txt').as_posix()}",)),
    "fuzz": ((), (f"-r {(ROOT / 'requirements' / 'fuzz.txt').as_posix()}",)),
    "dev": (("dev",), _FUSE + _CONTAINER),
    "dev-sign": (("dev", "sign", "sso", "ask", "s3", "azure"), ()),
    "dev-server": (("dev", "sign", "sso", "saml", "ask", "s3", "azure"), _FUSE + _CONTAINER),
    "dev-sci": (("dev", "sci"), ()),
    "dev-all": (("dev", "watch", "sci", "math", "quant", "sign", "sso", "ask", "s3", "azure"), _FUSE + _CONTAINER),
    "dev-bench": (("dev", "benchmarks", "sign"), ()),
    "dev-driver": (("dev", "watch", "sci", "math", "quant", "sign", "sso", "ask", "s3", "azure", "lightning", "transformers"), _FUSE + _CONTAINER + _INTEGRATIONS),
    "dev-mps": ((), ("torch>=2.9", "safetensors>=0.4")),  # the loading test on Apple's runner
    # what the kernel module's VM test installs next to the two packages of this checkout
    "kmod": ((), ("mfusepy>=3.1,<4",)),
    # the real tools whose files and servers the import sources read, for integrations-nightly.yml
    "dev-integrations": (("dev", "s3", "azure"), ("PyYAML>=6.0", "google-auth>=2.29", "pyarrow>=15.0", "oxenai>=0.72", "sacred>=0.8", "trackio>=0.1")),
    "dev-tf": (("dev",), ("tensorflow>=2.20", "fsspec>=2024.2")),  # the one adapter the other locks cannot carry
    "dev-plugins": (("dev", "lightning", "transformers", "mlflow", "pytorch", "sign", "ask", "s3", "azure",
                     "keras", "jax", "accelerate", "peft", "trl", "sklearn", "xgboost", "lightgbm", "jupyter"),
                    ("tensorboard>=2.16", "dvc>=3.55,<4", "dvc-http>=2.32", "deltalake>=1.0", "pyiceberg[sql-sqlite]>=0.9",
                                                        "fastavro>=1.9", "pyarrow>=15.0")),  # what the migration tests write data with
    # the workflow tools, too large or too strict about versions to share an environment with the training libraries
    "dev-orchestration": (("dev", "prefect", "dagster", "ray"), ()),
    "dev-airflow": (("dev", "airflow"), ()),
    # the data tools docs/driver/integrations/data-tools.md shows, each of whose examples runs as a test
    "dev-datatools": (("dev",), ("pandas", "polars", "duckdb", "pyarrow", "dask[dataframe]", "ray[data]>=2.40", "datasets",
                                 "safetensors", "jax")),
    "engine": (("sso", "saml", "sign", "s3", "azure"), _FUSE),
    "csi": ((), _FUSE + _CONTAINER),  # the image of the Kubernetes driver and of the container helper
    "dev-audit": (("dev", "sign", "watch", "ask", "s3", "azure"), ()),
    "tools-lint": ((), ("ruff",)),
    "tools-types": ((), ("mypy", "types-PyYAML", "types-requests")),
    "tools-build": ((), ("build", "twine")),
    "tools-yaml": ((), ("pyyaml",)),
    "tools-security": ((), ("pip-audit", "bandit", "reuse")),
    "tools-cpp": ((), ("gcovr",)),
    "tools-lock": ((), ("uv",)),  # compiles lock files in CI
}

LOCAL_PACKAGES = ("aether-vault-plugin-sdk",)


def source_digest(profile: str) -> str:
    """Digest of everything a lock depends on: the profile definition, pyproject.toml and the pinned tool files."""
    import hashlib

    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8").replace("\r\n", "\n")
    blob = repr(PROFILES[profile]).replace(ROOT.as_posix(), "<root>") + pyproject.split("\n[tool.", 1)[0]  # build-system + project tables only
    blob += META_DEPS.read_text(encoding="utf-8").replace("\r\n", "\n")
    for name in ("docs.txt", "fuzz.txt", "security-constraints.txt"):
        blob += (ROOT / "requirements" / name).read_text(encoding="utf-8").replace("\r\n", "\n")
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


# Tool sets whose pinned versions need a newer interpreter than the product floor.
PYTHON_FLOOR = {"docs": "3.12", "fuzz": "3.11", "dev-bench": "3.11", "tools-security": "3.11", "dev-plugins": "3.12", "dev-driver": "3.14", "engine": "3.12", "csi": "3.12", "dev-tf": "3.12", "dev-mps": "3.14", "kmod": "3.13", "dev-integrations": "3.12", "dev-orchestration": "3.12",
                "dev-airflow": "3.12", "dev-datatools": "3.12"}

# Profiles resolved for one platform instead of universally: the CPU torch wheels exist only for it.
PLATFORM_PROFILES = {
    "dev-plugins": ["--python-platform", "x86_64-manylinux_2_28", "--extra-index-url", "https://download.pytorch.org/whl/cpu", "--index-strategy", "unsafe-best-match"],
    "dev-driver": ["--python-platform", "x86_64-manylinux_2_28", "--extra-index-url", "https://download.pytorch.org/whl/cpu", "--index-strategy", "unsafe-best-match"],
    "engine": ["--python-platform", "x86_64-manylinux_2_28"],
    "dev-tf": ["--python-platform", "x86_64-manylinux_2_28"],
    "dev-mps": ["--python-platform", "aarch64-apple-darwin"],
    "dev-integrations": ["--python-platform", "x86_64-manylinux_2_28"],
    "dev-orchestration": ["--python-platform", "x86_64-manylinux_2_28"],
    "dev-airflow": ["--python-platform", "x86_64-manylinux_2_28"],
    "dev-datatools": ["--python-platform", "x86_64-manylinux_2_28"],
    "csi": ["--python-platform", "x86_64-manylinux_2_28"],
    "kmod": ["--python-platform", "x86_64-manylinux_2_28"],
}

# Environment for one profile. uv resolves macOS for its oldest supported version unless told otherwise, and the
# patched torch wheels need macOS 14.
PLATFORM_ENV = {"dev-mps": {"MACOSX_DEPLOYMENT_TARGET": "14.0"}}


def requirement_lines(profile: str) -> list[str]:
    """What the profile installs, as plain requirement strings: the Lite base, plus the Main dependencies and extras."""
    import tomllib

    extras, reqs = PROFILES[profile]
    lines = list(reqs)
    if not (extras or profile in ("runtime", "lite", "lock-lite", "lock-main", "csi", "kmod")):
        return lines
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    meta = json.loads(META_DEPS.read_text(encoding="utf-8"))
    # built from this checkout like Lite itself, so never resolved against an index
    lines += [dep for dep in project["dependencies"] if not dep.startswith(LOCAL_PACKAGES)]
    if profile not in LITE_ONLY:
        lines += meta["main"]
    for extra in extras:
        if extra in project["optional-dependencies"]:
            lines += project["optional-dependencies"][extra]
        if extra in meta["extras"]:
            lines += [dep for item in meta["extras"][extra]
                      for dep in (meta["extras"][item[1:]] if item.startswith("@") else [item])]
    return list(dict.fromkeys(lines))


def flat_requirements() -> str:
    """requirements.txt, written from the two places that declare the floors. Nothing installs from it; Dependabot and the
    advisory scanners read it, so it must say what the packages really ask for."""
    import tomllib

    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    meta = json.loads(META_DEPS.read_text(encoding="utf-8"))
    lines = [dep for dep in pyproject["project"]["dependencies"] if not dep.startswith(LOCAL_PACKAGES)]
    lines += [dep for dep in pyproject["build-system"]["requires"] if dep.startswith("pybind11")]
    lines += meta["main"]
    head = ("# Generated by scripts/compile_requirements.py from pyproject.toml and packaging/aether-vault/deps.json.\n"
            "# Change a version floor there, not here.\n")
    return head + "".join(f"{line}\n" for line in dict.fromkeys(lines))


def lock_path(profile: str) -> Path:
    return LOCKS / f"{profile[len('lock-'):]}.txt" if profile.startswith("lock-") else OUT / f"{profile}.txt"


def _compile(profile: str, dest: Path, upgrade: bool = False) -> None:
    uv = shutil.which("uv")
    if uv is None:
        raise SystemExit("uv is required: pip install uv")
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "in.txt"
        src.write_text("\n".join(requirement_lines(profile)) + "\n", encoding="utf-8")
        cmd = [uv, "pip", "compile", str(src), *(PLATFORM_PROFILES.get(profile) or ["--universal"]), "--generate-hashes", "--python-version", PYTHON_FLOOR.get(profile, "3.11"),
               "--no-header", "--no-annotate", "--quiet", *(["--upgrade"] if upgrade else []), "-c", str(ROOT / "requirements" / "security-constraints.txt"), "-o", str(dest)]
        subprocess.run(cmd, check=True, cwd=ROOT, env={**os.environ, **PLATFORM_ENV.get(profile, {})})
    text = dest.read_text(encoding="utf-8").replace("\r\n", "\n")
    head = f"# Generated by scripts/compile_requirements.py ({profile}); do not edit.\n# source-digest: {source_digest(profile)}\n"
    dest.write_bytes((head + text).encode("utf-8"))


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--check", action="store_true", help="fail when a lock file is missing or older than pyproject.toml")
    parser.add_argument("--upgrade", action="store_true", help="take the newest versions; without it pins that still fit stay")
    args = parser.parse_args(argv)
    OUT.mkdir(parents=True, exist_ok=True)
    LOCKS.mkdir(parents=True, exist_ok=True)
    if args.check:
        stale = [p for p in PROFILES if f"source-digest: {source_digest(p)}" not in _read(lock_path(p))]
        if _read(FLAT).replace("\r\n", "\n") != flat_requirements():
            stale.append("requirements.txt")
        if stale:
            print("missing or stale (rerun scripts/compile_requirements.py): " + ", ".join(stale), file=sys.stderr)
            return 1
        return 0
    FLAT.write_bytes(flat_requirements().encode("utf-8"))
    for profile in PROFILES:
        _compile(profile, lock_path(profile), args.upgrade)
        print(f"compiled {profile}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
