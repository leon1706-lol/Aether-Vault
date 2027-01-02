"""The module's own checks (`avfs_rules.h`), compiled for this computer, against the same Lean cases as the Python rule."""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from av_areas.system.service.formal import load_cases
from av_driver.rules import kernelpath

SOURCE = Path(__file__).resolve().parents[3] / "packaging" / "aether-vault-kmod" / "src"

PROGRAM = """
#include <stdio.h>
#include <string.h>
#include "avfs_rules.h"

/* one path per line, as hexadecimal bytes; answers 0 or 1 */
int main(void)
{
    static char line[20000], path[10000];

    while (fgets(line, sizeof(line), stdin)) {
        unsigned long n = 0;
        unsigned int byte;
        char *at = line;

        while (sscanf(at, "%2x", &byte) == 1) {
            path[n++] = (char)byte;
            at += 2;
        }
        printf("%d\\n", avfs_path_accepted(path, n));
    }
    return 0;
}
"""


@pytest.fixture(scope="module")
def checker(tmp_path_factory) -> str:
    compiler_module = pytest.importorskip("setuptools._distutils.ccompiler")
    from setuptools._distutils.sysconfig import customize_compiler

    build = tmp_path_factory.mktemp("avfs")
    (build / "check.c").write_text(PROGRAM)
    compiler = compiler_module.new_compiler()
    try:
        customize_compiler(compiler)
        objects = compiler.compile([str(build / "check.c")], output_dir=str(build), include_dirs=[str(SOURCE)])
        compiler.link_executable(objects, "check", output_dir=str(build))
    except Exception as error:  # no C compiler on this computer
        pytest.skip(f"no C compiler: {error}")
    return str(next(p for p in build.iterdir() if p.stem == "check" and p.suffix in ("", ".exe")))


def ask(checker: str, paths: list[bytes]) -> list[bool]:
    text = "".join(path.hex() + "\n" for path in paths)
    out = subprocess.run([checker], input=text, capture_output=True, text=True, check=True).stdout.split()
    assert len(out) == len(paths)
    return [answer == "1" for answer in out]


def test_the_c_check_matches_the_lean_model(checker):
    # one string cannot say "no name at all" or keep a "/" inside a name apart, so those cases are the Python rule's alone
    cases = [c for c in load_cases("driver_kernelpath")["cases"]
             if c["input"]["path"] and not any("/" in part for part in c["input"]["path"]) and c["input"]["path"] != [""]]
    assert len(cases) >= 1500
    got = ask(checker, ["/".join(c["input"]["path"]).encode("utf-8") for c in cases])
    for case, answer in zip(cases, got):
        assert answer == case["expected"]["path"], case["input"]["path"]


def test_the_c_and_python_checks_agree_on_edges(checker):
    paths = [b"", b"a", b"/a", b"a/", b"a//b", b"a/./b", b"a/../b", b"...", b"a/..b", b"a\0b", b"x" * 255, b"x" * 256,
             b"/".join([b"x" * 255] * 16), b"/".join([b"x" * 255] * 16 + [b"b"]), "ü".encode() * 127, "ü".encode() * 128]
    got = ask(checker, paths)
    for path, answer in zip(paths, got):
        assert answer == (bool(path) and kernelpath.path_accepted(path.decode("utf-8").split("/"))), path
