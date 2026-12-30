import pytest
from av_plugin_example import FolderSource
from av_plugin_sdk.testing import SourceConformance


class TestFolderSource(SourceConformance):
    @pytest.fixture(autouse=True)
    def sample(self, tmp_path):
        (tmp_path / "models").mkdir()
        (tmp_path / "models" / "a.bin").write_bytes(b"weights" * 100)
        (tmp_path / "readme.md").write_bytes(b"a sample\n")
        self.folder = tmp_path

    def make_source(self, context):
        return FolderSource(context)

    def location(self):
        return str(self.folder)
