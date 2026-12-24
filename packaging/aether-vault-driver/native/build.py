"""Builds the C ABI client (`av_driver.h`) with the machine's C++ compiler, the one Python extensions are built with.

    python build.py OUTDIR              the static library and both examples
The hashing and JSON code are the repository's own (src/sha256*.cpp, src/json.hpp), so this needs a source checkout."""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
HASHING = ("sha256.cpp", "sha256_backend.cpp", "sha256_shani.cpp", "sha256_arm.cpp")


def build(out: Path) -> dict[str, Path]:
    """Compiles the library and the examples into `out`; returns name -> executable."""
    from setuptools._distutils.ccompiler import new_compiler
    from setuptools._distutils.sysconfig import customize_compiler

    compiler = new_compiler()
    customize_compiler(compiler)
    windows = compiler.compiler_type == "msvc"
    flags = ["/std:c++17", "/EHsc", "/W3", "/utf-8"] if windows else ["-std=c++17", "-Wall", "-Wextra", "-fPIC"]
    includes = [str(HERE / "include"), str(ROOT / "src")]
    sources = [str(HERE / "src" / "av_driver_c.cpp"), *(str(ROOT / "src" / name) for name in HASHING)]
    objects = compiler.compile(sources, output_dir=str(out / "obj"), include_dirs=includes, extra_postargs=flags)
    compiler.create_static_lib(objects, "av_driver", output_dir=str(out))
    c_object = compiler.compile([str(HERE / "examples" / "mount.c")], output_dir=str(out / "obj"), include_dirs=includes,
                                extra_postargs=["/W3", "/utf-8"] if windows else ["-std=c11", "-Wall", "-Wextra"])
    cpp_object = compiler.compile([str(HERE / "examples" / "status.cpp")], output_dir=str(out / "obj"), include_dirs=includes,
                                  extra_postargs=flags)
    made = {}
    for name, main in (("mount", c_object), ("status", cpp_object)):
        compiler.link_executable(main, name, output_dir=str(out), libraries=["av_driver"] + (["ws2_32"] if windows else []),
                                 library_dirs=[str(out)], target_lang="c++")
        made[name] = out / compiler.executable_filename(name)
    return made


if __name__ == "__main__":
    for program in build(Path(sys.argv[1] if len(sys.argv) > 1 else "build").resolve()).values():
        print(program)
