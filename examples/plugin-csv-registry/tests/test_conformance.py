import pytest
from av_plugin_csv_registry import CsvRegistrySource
from av_plugin_sdk.testing import SourceConformance


class TestCsvRegistry(SourceConformance):
    @pytest.fixture(autouse=True)
    def sample(self, tmp_path):
        (tmp_path / "v1.bin").write_bytes(b"one" * 100)
        (tmp_path / "v2.bin").write_bytes(b"two" * 200)
        (tmp_path / "registry.csv").write_bytes(b"version,file,comment\n1,v1.bin,first\n2,v2.bin,second\n")
        self.folder = tmp_path

    def make_source(self, context):
        return CsvRegistrySource(context)

    def location(self):
        return str(self.folder)
