"""The other side of decisions in the Driver's commands and the shared helpers they rest on."""
from __future__ import annotations

from click.testing import CliRunner

from av_engine import gguf_header
from av_areas.system.command import fs as cmd_fs
from av_cli.main import cli
from av_engine import fabric


def test_a_tensor_of_an_unknown_type_or_a_broken_block_has_no_size():
    assert gguf_header.data_bytes(10_000, [32]) is None
    blocked = next(kind for kind, known in gguf_header.TYPES.items() if known[1] > 1)
    assert gguf_header.data_bytes(blocked, [gguf_header.TYPES[blocked][1] + 1]) is None


def test_a_grant_with_times_that_are_not_numbers_is_not_signed():
    public = fabric.new_signer()[1]
    grant = {"project": "p", "commit": "c", "signature": "00", "issued": "1", "expires": 2}
    assert fabric.grant_is_signed(public, grant) is False


def test_a_label_needs_a_simple_key(tmp_path):
    result = CliRunner().invoke(cli, ["fs", "mount", str(tmp_path / "m"), "--repo", ".", "--label", "no key"])
    assert result.exit_code != 0 and "KEY=VALUE" in result.output


def test_provenance_of_a_changed_file_with_many_pieces(monkeypatch):
    piece = {"name": "", "digest": "a" * 64, "size": 1, "state": "verified", "verified_at": "now"}
    api = type("Api", (), {"provenance": staticmethod(lambda file: {"file": file, "commit": "c" * 64, "changed": True,
                                                                  "pieces": [piece] * 51})})
    monkeypatch.setattr(cmd_fs, "require_driver", lambda: api)
    result = CliRunner().invoke(cli, ["fs", "provenance", "f"])
    assert result.exit_code == 0, result.output
    assert "Changed in this folder" in result.output and "1 more pieces" in result.output
