"""Remaining gaps: lowmem outside-root files, math pair errors, freeze 403 parsing, legacy table adoption."""
import json
import types

import pytest
import sqlalchemy as sa
from click.testing import CliRunner

from python.av_areas.system.service import lowmem as lowmem_tests
from python.av_areas.research.service import maths
from python.av_cli.main import cli
from av_engine import remote


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    monkeypatch.setattr("python.av_engine.client.VaultClient.server_available", lambda self: False)
    assert CliRunner().invoke(cli, ["init", "--mode", "local", "--yes", "--no-repl"]).exit_code == 0
    return tmp_path


def test_lowmem_names_files_outside_the_checkout_by_absolute_path(tmp_path, monkeypatch):
    tests_dir = tmp_path / "root" / "tests"
    tests_dir.mkdir(parents=True)
    outside = tmp_path / "elsewhere" / "test_x.py"
    outside.parent.mkdir()
    outside.write_text("def test_a(): pass\n")

    def boom(*_a, **_k):
        raise RuntimeError("no subprocess")

    monkeypatch.setattr("python.av_engine.sysres.run_measured", boom)
    monkeypatch.setattr(lowmem_tests, "_wait_for_free_ram", lambda *_a, **_k: None)
    summary = lowmem_tests.run_lowmem(tests_dir, files=[str(outside)], state_path=tmp_path / "s.json",
                                      echo=lambda *_a: None)
    assert [f.path for f in summary.files] == [outside.as_posix()]
    assert summary.files[0].status == "timeout"


def test_equivalent_skips_sample_points_that_cannot_be_evaluated(monkeypatch):
    import sympy

    real_n = sympy.N

    def bad_n(expr, *a, **k):
        if getattr(expr, "free_symbols", None) == set() and a == (30,):  # only the sample-point evaluation
            raise ZeroDivisionError("pole")
        return real_n(expr, *a, **k)

    monkeypatch.setattr(sympy, "N", bad_n)
    out = maths.equivalent("x", "x + sin(x)/1000", samples=3, timeout=5)
    assert out["equivalent"] is None and out["method"] == "timeout"


def _run_math(monkeypatch, error, *args):
    def raiser(*_a, **_k):
        raise error

    monkeypatch.setattr(maths, "equivalent", raiser)
    return CliRunner().invoke(cli, ["--output", "json", "math", "sympy", "x", "x", *args])


def test_math_pair_with_missing_extra_is_a_validation_error(monkeypatch):
    from python.av_engine.sci.formats import MissingExtra

    result = _run_math(monkeypatch, MissingExtra("pip install aether-vault[math]"))
    assert result.exit_code == 15


def test_math_pair_with_an_unexpected_error_propagates(monkeypatch):
    result = _run_math(monkeypatch, KeyError("boom"))
    assert isinstance(result.exception, KeyError)


def test_freeze_403_with_an_unparseable_body_is_scope_denied(repo, monkeypatch):
    def bad_json():
        raise ValueError("not json")

    resp = types.SimpleNamespace(status_code=403, text="", json=bad_json)
    client = types.SimpleNamespace(server_url="http://x", server_available=lambda: True,
                                   session=types.SimpleNamespace(post=lambda *_a, **_k: resp))
    monkeypatch.setattr(remote, "registry", lambda _r: client)
    result = CliRunner().invoke(cli, ["--output", "json", "freeze", "on"])
    assert result.exit_code == 20
    assert json.loads(result.output)["error"]["code"] == "scope_denied"


def test_legacy_volume_gets_only_its_missing_tables():
    from python.av_server import database
    from python.av_server.models import Base

    simple = next(t for t in Base.metadata.sorted_tables
                  if not any(isinstance(c.type, sa.ARRAY) for c in t.columns) and not t.foreign_keys)
    existing = {t.name for t in Base.metadata.sorted_tables} - {simple.name}
    engine = sa.create_engine("sqlite://")
    with engine.begin() as conn:
        database._create_missing_tables(conn, existing)
        assert sa.inspect(conn).get_table_names() == [simple.name]
