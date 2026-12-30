"""The C++ example plugin, built here and held to the conformance tests of every Python adapter."""
import json
import os
from pathlib import Path

import pytest

from av_integrations.plugins.process import PluginSource
from av_plugin_sdk import Scope, manifest
from av_plugin_sdk.errors import NotFound
from av_plugin_sdk.testing import SourceConformance

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / "examples" / "plugin-native"


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    from setuptools._distutils.ccompiler import new_compiler
    from setuptools._distutils.errors import CCompilerError, DistutilsError
    from setuptools._distutils.sysconfig import customize_compiler

    out = tmp_path_factory.mktemp("native")
    compiler = new_compiler()
    customize_compiler(compiler)
    try:
        objects = compiler.compile(
            [os.path.relpath(EXAMPLE / "folder_source.cpp")], output_dir=str(out), include_dirs=[str(ROOT / "src")],
            extra_postargs=["/std:c++17", "/EHsc", "/utf-8"] if os.name == "nt" else ["-std=c++17"])
        compiler.link_executable(objects, "folder_source", output_dir=str(out),
                                 libraries=[] if os.name == "nt" else ["stdc++"])
    except (CCompilerError, DistutilsError) as error:  # pragma: no cover - a machine without a C++ compiler
        if os.environ.get("CI"):
            raise
        pytest.skip(f"no C++ compiler: {error}")
    return out


def native(built, context=None):
    data = json.loads((EXAMPLE / "plugin.json").read_text(encoding="utf-8"))
    data["entry"] = "folder_source.exe" if os.name == "nt" else "folder_source"
    return PluginSource(built, manifest.Manifest.from_json(data), context, timeout=60)


@pytest.fixture
def sample(tmp_path):
    folder = tmp_path / "sample"
    (folder / "data" / "räume").mkdir(parents=True)
    (folder / "model.bin").write_bytes(bytes(range(256)) * 8192)
    (folder / "data" / "räume" / "a b.csv").write_bytes(b"x,y\n1,2\n")
    return folder


class TestConformance(SourceConformance):
    @pytest.fixture(autouse=True)
    def _paths(self, built, sample):
        self.built, self.sample = built, sample

    def make_source(self, context):
        return native(self.built, context)

    def location(self):
        return str(self.sample)


def test_what_it_refuses(built, sample, tmp_path):
    source = native(built)
    try:
        assert source.detect(str(tmp_path / "gone")) is None
        with pytest.raises(NotFound, match="not a folder"):
            source.inspect(str(tmp_path / "gone"), Scope())
        assert source.inspect(str(sample), Scope()).files == 2  # it goes on after a refusal
    finally:
        source.close()
