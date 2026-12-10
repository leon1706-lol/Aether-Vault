"""V1.9.0: for generated commit sequences the SDK and the CLI report identical status, log and semantic diff (one code path)."""
import json

import pytest

hypothesis = pytest.importorskip("hypothesis")
from click.testing import CliRunner  # noqa: E402
from hypothesis import HealthCheck, given, settings, strategies as st  # noqa: E402

from av_sdk import Repo  # noqa: E402
from python.av_cli.main import cli  # noqa: E402

NAMES = st.sampled_from(["a.txt", "b.txt", "c.bin", "d/e.txt"])
FILES = st.dictionaries(NAMES, st.binary(min_size=1, max_size=40), min_size=1, max_size=3)


def _cli(path, *args):
    import os

    old = os.getcwd()
    os.chdir(path)
    try:
        res = CliRunner().invoke(cli, ["--output", "json", *args])
    finally:
        os.chdir(old)
    return json.loads(res.output)["data"]


@settings(max_examples=8, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(first=FILES, second=FILES, msg=st.text(alphabet="abcdef ", min_size=1, max_size=12))
def test_status_log_and_diff_agree_between_sdk_and_cli(tmp_path_factory, unreachable_client, first, second, msg):
    import os

    path = tmp_path_factory.mktemp("parity")
    old = os.getcwd()
    os.chdir(path)
    try:
        assert CliRunner().invoke(cli, ["init", "--mode", "local", "--yes", "--no-repl"]).exit_code == 0
    finally:
        os.chdir(old)
    with Repo(path) as r:
        for files in (first, second):
            for name, blob in files.items():
                (path / name).parent.mkdir(parents=True, exist_ok=True)
                (path / name).write_bytes(blob)
            r.add(".")
            try:
                r.commit(msg.strip() or "m", no_upload=True)
            except Exception:  # an unchanged second round has nothing to commit
                pass
        assert r.status() == _cli(path, "status")
        assert [c["hash"] for c in r.log()] == [c["hash"] for c in _cli(path, "log")["commits"]]
        assert r.diff_semantic()["summary"] == _cli(path, "diff")["summary"]
