"""`av inspect` on empty, truncated and wrongly-labelled files of every claimed format: a clean envelope, never a traceback."""
from __future__ import annotations

import json

import pytest
from click.testing import CliRunner

from python.av_cli.main import cli
from python.av_engine.sci.formats import EXTENSIONS

CONTENTS = {
    "empty": b"",
    "garbage": b"\x00\x01not a real file\xff" * 8,
    "truncated-header": b"\x89HDF\r\n\x1a\n\x00",
}


@pytest.mark.parametrize("extension", sorted(EXTENSIONS))
@pytest.mark.parametrize("kind", sorted(CONTENTS))
def test_inspect_never_raises_on_a_bad_file(tmp_path, extension, kind):
    path = tmp_path / f"bad{extension}"
    path.write_bytes(CONTENTS[kind])
    result = CliRunner().invoke(cli, ["--output", "json", "inspect", str(path)])
    assert not isinstance(result.exception, (AttributeError, KeyError, IndexError, TypeError, UnicodeDecodeError)), repr(result.exception)
    envelope = json.loads(result.output)
    if not envelope["ok"]:
        assert envelope["error"]["code"] in {"validation", "not_a_repo", "nothing_to_commit"} and envelope["error"]["message"]
        assert result.exit_code != 0
    else:
        assert result.exit_code == 0
