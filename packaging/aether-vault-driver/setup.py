"""`aether-vault-driver`: AV Driver. Its own version (the `VERSION` file) and release lifecycle, `driver-v*` tags.
Depends on AV Lite; never on AV Main."""
from pathlib import Path

from setuptools import setup
from setuptools.command.sdist import sdist

HERE = Path(__file__).resolve().parent
RELEASED_FLOOR = "1.15"  # the first AV Lite with `av_sdk.storage`


def lite_floor() -> str:
    """The oldest AV Lite this build accepts. Inside the monorepo an unreleased AV Lite (a dev version below 1.15) is accepted at its
    own version, so checkouts and images built before the tag install; a release, or a build from the sdist, asks for 1.15."""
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


class SdistWithFloor(sdist):
    def make_release_tree(self, base_dir, files):
        super().make_release_tree(base_dir, files)
        (Path(base_dir) / "LITE_FLOOR").write_text(lite_floor() + "\n", encoding="utf-8")


if __name__ == "__main__":
    version = (HERE / "VERSION").read_text(encoding="utf-8").strip()
    # mfusepy: the FUSE binding of the Linux and macOS adapter; it loads the system's libfuse at run time
    setup(version=version, install_requires=[f"aether-vault-lite>={lite_floor()},<2", "mfusepy>=3.1,<4; sys_platform != 'win32'"],
          cmdclass={"sdist": SdistWithFloor})
