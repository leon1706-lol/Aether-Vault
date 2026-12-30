import os

import pytest

from av_integrations import adapters
from av_integrations.adapters.folder import FolderSource
from av_plugin_sdk.errors import NotFound, Unsupported
from av_plugin_sdk.testing import SourceConformance
from av_plugin_sdk.types import Scope
from golden_case import Golden


@pytest.fixture
def sample(tmp_path):
    root = tmp_path / "sample"
    (root / "data").mkdir(parents=True)
    (root / "data" / "a.bin").write_bytes(bytes(range(256)) * 4)
    (root / "train.py").write_bytes(b"print(1)\n")
    (root / ".avignore").write_bytes(b"*.tmp\n")
    (root / "x.tmp").write_bytes(b"ignored")
    return root


class TestConformance(Golden, SourceConformance):
    @pytest.fixture(autouse=True)
    def _sample(self, sample):
        self.sample = sample

    def make_source(self, context):
        return FolderSource(context)

    def location(self):
        return str(self.sample)


def test_what_is_left_out(sample, tmp_path):
    source = FolderSource()
    seen = source.inspect(str(sample), Scope())
    assert seen.files == 3 and seen.bytes == 1024 + 9 + 6
    assert source.inspect(str(sample), Scope(select=("*.py",))).files == 1
    assert source.inspect(str(sample), Scope(since="2100-01-01T00:00:00+00:00")).files == 0
    if os.name != "nt":
        os.symlink("train.py", sample / "link")
        (sample / "train.py").chmod(0o755)
        seen = source.inspect(str(sample), Scope())
        assert [w.code for w in seen.warnings] == ["link"]
        assert next(source.revisions(Scope())).extra == {"modes": {"train.py": "exec"}}
    assert source.detect(str(tmp_path / "no")) is None
    source.root = tmp_path / "gone"
    with pytest.raises(NotFound):
        list(source.files("x"))


def test_the_registry(sample):
    name, found = adapters.detect(str(sample))
    assert name == "folder" and found.platform == "folder"
    with pytest.raises(Unsupported):
        adapters.create("no-such")
    with pytest.raises(NotFound):
        adapters.detect(str(sample / "missing"))
