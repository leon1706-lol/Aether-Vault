"""`aether-vault-driver`: AV Driver. Its own version (the `VERSION` file) and release lifecycle, `driver-v*` tags.
Depends on AV Lite; never on AV Main."""
import importlib.util
import os
import shutil
from pathlib import Path

from setuptools import setup
from setuptools.command.build_ext import build_ext
from setuptools.command.sdist import sdist

HERE = Path(__file__).resolve().parent
RELEASED_FLOOR = "1.16"  # the first AV Lite whose `av_sdk.storage` names a version without reading it


def lite_floor() -> str:
    """The oldest AV Lite this build accepts. Inside the monorepo an unreleased AV Lite (a dev version below 1.16) is accepted at its
    own version, so checkouts and images built before the tag install; a release, or a build from the sdist, asks for 1.16."""
    recorded = HERE / "LITE_FLOOR"  # written into the sdist, so a wheel built from it asks for what the checkout asked for
    if recorded.is_file():
        return recorded.read_text(encoding="utf-8").strip()
    root = HERE.parents[1]
    if not (root / "python" / "av_cli").is_dir():
        return RELEASED_FLOOR
    from packaging.version import Version
    from setuptools_scm import get_version

    lite = Version(get_version(root=str(root), fallback_version="0.0.0.dev0",
                               git_describe_command=["git", "describe", "--dirty", "--tags", "--long", "--match", "v[0-9]*"]))
    return lite.public if lite.is_devrelease and lite < Version(RELEASED_FLOOR) else RELEASED_FLOOR


def common_headers() -> str:
    """The C++ headers shared with the engine: `src/common` in the repository, and the copy the sdist carries."""
    return "../../src/common" if (HERE.parents[1] / "src" / "common").is_dir() else "native/common"


def native_modules() -> list:
    """The compiled read path. Optional: without a compiler the Driver works, with every read answered by Python. Release
    builds set AV_REQUIRE_DRIVER_NATIVE=1, so that a wheel never ships without it."""
    required = os.environ.get("AV_REQUIRE_DRIVER_NATIVE", "").strip().lower() in ("1", "true", "yes")
    try:
        from pybind11.setup_helpers import Pybind11Extension
    except ImportError:
        if required:
            raise
        return []
    flags = ["/O2", "/W3"] if os.name == "nt" else ["-O3", "-Wall", "-Wextra"]
    extra = os.environ.get("AV_NATIVE_SANITIZE_FLAGS", "").split()
    if os.environ.get("AV_COVERAGE") == "1" and os.name != "nt":
        extra += ["--coverage", "-fprofile-update=atomic", "-O0"]  # atomic: threaded counters must not go negative
    sources = sorted(path.relative_to(HERE).as_posix() for path in (HERE / "native" / "src" / "core").glob("*.cpp"))
    module = Pybind11Extension("av_driver._core", sources, cxx_std=17, extra_compile_args=flags + extra, extra_link_args=extra,
                               include_dirs=["native/src/core", common_headers()], depends=sorted(
                                   path.relative_to(HERE).as_posix() for path in (HERE / "native" / "src" / "core").glob("*.h")))
    module.optional = not required
    return [module]


class BuildExt(build_ext):
    """Compiles the source files at once, with the repository's `scripts/native_parallel.py` (a build from the sdist has none)."""

    def build_extensions(self):
        path = HERE.parents[1] / "scripts" / "native_parallel.py"
        if path.is_file():
            spec = importlib.util.spec_from_file_location("av_native_parallel", path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            module.compile_in_parallel(self.compiler)
        super().build_extensions()


class StandaloneSdist(sdist):
    def make_release_tree(self, base_dir, files):
        super().make_release_tree(base_dir, files)
        (Path(base_dir) / "LITE_FLOOR").write_text(lite_floor() + "\n", encoding="utf-8")
        common = HERE.parents[1] / "src" / "common"
        if common.is_dir():  # an sdist made from an sdist already has them in native/common
            shutil.copytree(common, Path(base_dir) / "native" / "common", ignore=shutil.ignore_patterns("*.md"))


if __name__ == "__main__":
    version = (HERE / "VERSION").read_text(encoding="utf-8").strip()
    # mfusepy: the FUSE binding of the Linux and macOS adapter; it loads the system's libfuse at run time
    setup(version=version, install_requires=[f"aether-vault-lite>={lite_floor()},<2", "mfusepy>=3.1,<4; sys_platform != 'win32'"],
          cmdclass={"sdist": StandaloneSdist, "build_ext": BuildExt}, ext_modules=native_modules())
