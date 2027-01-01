"""What users and programs see of AV, recorded in `tests/golden/surface/`: every `--help`, the JSON of a scripted
session, exit codes, SDK signatures, the HTTP API and the database schema. A restructuring must not change any of
it. After a wanted change: `AV_UPDATE_GOLDEN=1 pytest tests/test_surface_golden.py`, then read the diff."""
from __future__ import annotations

import inspect
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import click
import pytest
from click.testing import CliRunner

from python.av_engine import editions
from python.av_cli import core
from python.av_cli.main import cli

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = Path(__file__).parent / "golden" / "surface"
UPDATE = bool(os.environ.get("AV_UPDATE_GOLDEN"))
pytestmark = pytest.mark.skipif(not editions.main_installed(), reason="the recorded surface is AV Main's")


def _check(name: str, text: str) -> None:
    path = GOLDEN / name
    if UPDATE:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))
    expected = path.read_text(encoding="utf-8").replace("\r\n", "\n")
    assert text.splitlines() == expected.splitlines(), f"{name} changed; see this file's first lines"


def _commands(group: click.Group, path: tuple[str, ...] = ()):
    yield path
    for name in sorted(group.list_commands(None)):
        command = group.get_command(None, name)
        if isinstance(command, click.Group):
            yield from _commands(command, path + (name,))
        else:
            yield path + (name,)


def test_help_of_every_command(monkeypatch):
    monkeypatch.setenv("AV_CLIENT_EDITION", "main")
    parts = []
    for path in _commands(cli):
        result = CliRunner().invoke(cli, [*path, "--help"], prog_name="av", terminal_width=100, max_content_width=100)
        assert result.exit_code == 0, (path, result.output)
        parts.append(f"$ {' '.join(('av', *path))} --help\n{result.output}")
    _check("help.txt", "\n".join(parts))


def test_exit_codes():
    codes = {name: value for name, value in vars(core).items() if name.startswith("EXIT_")}
    _check("exit_codes.json", json.dumps({"constants": codes, "errors": core._EXIT_CODES}, indent=1, sort_keys=True))


_VOLATILE = (
    (re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b"), "<uuid>"),
    (re.compile(r"\d{4}-\d\d-\d\d[T ]\d\d:\d\d(:\d\d(\.\d+)?)?(Z|[+-]\d\d:?\d\d)?"), "<time>"),
)
_HEX = re.compile(r"(?<![0-9a-f])[0-9a-f]{7,64}(?![0-9a-f])")
#: Values that differ between machines or runs.
_VOLATILE_KEYS = {"author", "version", "timestamp", "created_at", "duration_seconds", "elapsed_seconds", "mtime",
                  "project_id", "project_name"}


def _stable(value, repo: str, hashes: set[str]):
    """`value` with the parts that change from run to run named; `hashes` are the full ids that occurred, so that
    their short forms are recognised too."""
    if isinstance(value, dict):
        return {_stable(key, repo, hashes): "<varies>" if key in _VOLATILE_KEYS and item is not None
                else _stable(item, repo, hashes) for key, item in value.items()}
    if isinstance(value, list):
        return [_stable(item, repo, hashes) for item in value]
    if isinstance(value, str):
        value = value.replace(repo, "<repo>").replace(repo.replace("\\", "/"), "<repo>").replace("\\", "/")
        for pattern, name in _VOLATILE:
            value = pattern.sub(name, value)
        value = _HEX.sub(lambda m: ("<hash>" if len(m[0]) == 64 else "<short>")
                         if len(m[0]) == 64 or any(full.startswith(m[0]) for full in hashes) else m[0], value)
    return value


SESSION = (
    "status", "add data/train.csv", "status", "commit -m first --no-upload --metric loss=0.5", "log",
    "branch experiment", "switch experiment", "add data/more.csv", "commit -m second --no-upload --tag keep",
    "diff main", "show HEAD", "tag v1", "branch", "ls-files", "switch main", "merge experiment", "reflog",
    "stash list", "run start trial", "run finish", "run list", "context note careful", "policy list",
    "commit -m empty --no-upload", "show nothing", "nonsense",
)


def test_json_of_a_scripted_session(repo, monkeypatch):
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    monkeypatch.setenv("AV_CLIENT_EDITION", "main")
    (repo / "data").mkdir()
    (repo / "data" / "train.csv").write_bytes(b"x,y\n1,2\n")
    (repo / "data" / "more.csv").write_bytes(b"x,y\n3,4\n")
    answers = []
    for line in SESSION:
        result = CliRunner().invoke(cli, ["--output", "json", *line.split()])
        answers.append((line, result.exit_code, result.output))
    hashes = {found for _, _, out in answers for found in re.findall(r"(?<![0-9a-f])[0-9a-f]{64}(?![0-9a-f])", out)}
    steps = []
    for line, code, out in answers:
        try:
            answer = json.loads(out)
        except ValueError:
            answer = out
        steps.append({"command": f"av {line}", "exit": code, "answer": _stable(answer, str(repo), hashes)})
    _check("session.json", json.dumps(steps, indent=1, sort_keys=True))


def test_sdk_signatures():
    from python import av_sdk

    lines = [f"av_sdk.__all__ = {sorted(av_sdk.__all__)}"]
    for name in sorted(av_sdk.__all__):
        cls = getattr(av_sdk, name)
        if not inspect.isclass(cls):
            lines.append(f"{name}{inspect.signature(cls)}")
            continue
        for member, value in sorted(inspect.getmembers(cls)):
            if member.startswith("_") and member != "__init__":
                continue
            if inspect.isfunction(value) or inspect.ismethod(value):
                lines.append(f"{name}.{member}{inspect.signature(value)}")
            elif isinstance(value, property):
                lines.append(f"{name}.{member}  (property)")
    _check("sdk.txt", "\n".join(lines).replace("python.av_", "av_"))  # tests use both names for one module


_SERVER = """
import json, sys
from python.av_server.server import app
from python.av_server.models import Base
api = app.openapi()
api["info"]["version"] = "<version>"
schema = {}
for table in Base.metadata.sorted_tables:
    schema[table.name] = {
        "columns": [f"{c.name} {c.type}{'' if c.nullable else ' not null'}{' primary key' if c.primary_key else ''}"
                    for c in table.columns],
        "foreign_keys": sorted(f"{k.parent.name} -> {k.target_fullname}" for k in table.foreign_keys),
        "indexes": sorted(f"{i.name} ({', '.join(c.name for c in i.columns)}){' unique' if i.unique else ''}"
                          for i in table.indexes),
    }
json.dump({"openapi": api, "schema": schema}, sys.stdout, sort_keys=True)
"""


_SAML = "/api/auth/saml"  # routes that exist only with the [saml] extra installed


def _check_api(api: dict) -> None:
    mounted = any(path.startswith(_SAML) for path in api["paths"])
    assert mounted or not UPDATE, "record with the [saml] extra installed"
    if not mounted:
        expected = json.loads((GOLDEN / "openapi.json").read_text(encoding="utf-8"))
        expected["paths"] = {path: item for path, item in expected["paths"].items() if not path.startswith(_SAML)}
        assert api == expected, "openapi.json changed"
        return
    _check("openapi.json", json.dumps(api, indent=1, sort_keys=True))


def test_the_api_without_the_saml_routes():
    expected = json.loads((GOLDEN / "openapi.json").read_text(encoding="utf-8"))
    expected["paths"] = {path: item for path, item in expected["paths"].items() if not path.startswith(_SAML)}
    if not UPDATE:
        _check_api(expected)


def test_http_api_and_database_schema(tmp_path):
    pytest.importorskip("fastapi")
    # Its own process: the server reads its settings once, at import, and other tests set their own.
    env = {key: value for key, value in os.environ.items() if not key.startswith("AV_")}
    env.update(AV_DATA_DIR=str(tmp_path), PYTHONPATH=str(ROOT), PYTHONIOENCODING="utf-8")
    result = subprocess.run([sys.executable, "-c", _SERVER], cwd=ROOT, env=env, capture_output=True, text=True,
                            encoding="utf-8", timeout=120)
    assert result.returncode == 0, result.stderr[-2000:]
    seen = json.loads(result.stdout)
    _check_api(seen["openapi"])
    _check("schema.json", json.dumps(seen["schema"], indent=1, sort_keys=True))
