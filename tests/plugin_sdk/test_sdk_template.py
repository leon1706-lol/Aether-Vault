"""The template plugin passes the conformance suite, and a deliberately wrong adapter does not."""
import pytest
from av_plugin_example import FolderSource
from av_plugin_sdk import FileItem, Revision
from av_plugin_sdk.testing import SourceConformance, safe_path, snapshot


class TestTemplate(SourceConformance):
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


class Writes(FolderSource):
    def inspect(self, location, scope):
        (__import__("pathlib").Path(location) / "cache").write_bytes(b"x")
        return super().inspect(location, scope)


class ChildFirst(FolderSource):
    def revisions(self, scope, after=None):
        yield Revision(id="b", parents=("a",))
        yield Revision(id="a")


class WrongSize(FolderSource):
    def files(self, revision):
        for item in super().files(revision):
            yield FileItem(path=item.path, size=item.size + 1)


@pytest.mark.parametrize("wrong,check", [
    (Writes, "test_reading_everything_changes_nothing"),
    (ChildFirst, "test_parents_come_before_children"),
    (WrongSize, "test_files_have_safe_paths_and_true_sizes_and_hashes"),
])
def test_the_suite_catches_a_wrong_adapter(tmp_path, wrong, check):
    (tmp_path / "f").write_bytes(b"abc")
    suite = TestTemplate()
    suite.folder = tmp_path
    suite.make_source = wrong
    with pytest.raises(AssertionError):
        getattr(suite, check)()


@pytest.mark.parametrize("path", ["", "/a", "a//b", "../a", "a/../b", "a\\b", "C:/a", "a\0", "./a"])
def test_paths_that_lead_elsewhere_are_refused(path):
    assert not safe_path(path)


def test_a_snapshot_of_a_file_and_of_an_address(tmp_path):
    (tmp_path / "one").write_bytes(b"1")
    assert list(snapshot(str(tmp_path / "one"))) == ["one"]
    assert snapshot("s3://bucket") == {}


def test_the_base_suite_has_to_be_told_what_to_test():
    with pytest.raises(NotImplementedError):
        SourceConformance().make_source(None)
    with pytest.raises(NotImplementedError):
        SourceConformance().location()


class WithReference(FolderSource):
    """A file left at the source, a one-byte file and a hash of a kind the suite cannot compute."""

    def files(self, revision):
        self.context.log("listing", step="files")
        yield from super().files(revision)
        yield FileItem(path="far.bin", size=10, reference="s3://bucket/far.bin")
        yield FileItem(path="tiny", size=1, hashes={"crc32c": "00"}, key="tiny")


def test_referenced_files_are_not_opened(tmp_path):
    (tmp_path / "tiny").write_bytes(b"1")
    suite = TestTemplate()
    suite.folder, suite.make_source = tmp_path, WithReference
    suite.test_files_have_safe_paths_and_true_sizes_and_hashes()
    suite.test_reading_from_an_offset_gives_the_rest()
    suite.test_the_mapping_table_is_sound_and_logs_use_the_shared_fields()
