"""The runs area through `operations.run`, without the command line: refusals are `AVError`, results are plain data,
and `av_cli.frame` turns a refusal into the command's envelope."""
from __future__ import annotations

import json

import click
import pytest
from click.testing import CliRunner

from av_areas.runs import area, contracts
from av_areas.runs.service import env as env_service
from av_areas.runs.service import runs as run_service
from av_cli import frame
from av_cli.main import cli
from av_core import operations
from av_core.errors import AVError
from av_sdk import Repo


def test_every_operation_resolves_to_a_service_function():
    for operation in area.AREA.operations:
        assert callable(operations.resolve(operation)), operation.id


def test_a_request_of_the_wrong_type_is_refused(tmp_path):
    with pytest.raises(AVError) as refused:
        operations.run(area.START, contracts.Nothing(), operations.Context(root=tmp_path))
    assert refused.value.code == "validation"


def test_unit_operations_need_no_repository():
    data = operations.run(area.CONVERT_UNITS, contracts.ConvertUnits(1.0, "m", "ft"), operations.Context())
    assert round(data["result"], 4) == 3.2808


@pytest.mark.parametrize("operation, request_", [
    (area.STATS, contracts.Statistics()),
    (area.CHECK_UNITS, contracts.CheckUnits(expected=("alt=m",))),
    (area.INSPECT, contracts.InspectFile("HEAD:nowhere.npz")),
])
def test_what_needs_a_repository_says_so_when_there_is_none(operation, request_):
    with pytest.raises(AVError) as refused:
        operations.run(operation, request_, operations.Context())
    assert refused.value.code == "not_a_repo"


def test_the_repository_is_looked_for_only_when_it_is_needed(tmp_path):
    asked = []

    def repo():
        asked.append(True)
        return Repo.init(tmp_path / "r").path

    context = operations.Context(extra={"repo": repo})
    operations.run(area.STATS, contracts.Statistics(hints="off"), context)
    assert not asked
    assert operations.run(area.STATS, contracts.Statistics(), context)["commits"] == 0 and asked


def test_a_card_of_another_kind_is_refused(tmp_path):
    root = Repo.init(tmp_path / "r").path
    with pytest.raises(AVError, match="kind must be"):
        operations.run(area.CARD, contracts.MakeCard(kind="poster"), operations.Context(root=root))


def test_the_command_frame_ends_a_refused_command_with_its_code(monkeypatch):
    seen = []

    @click.command("probe")
    def probe():
        frame.run(area.CONVERT_UNITS, contracts.ConvertUnits(1.0, "m", "s"), before_refusal=seen.append)

    result = CliRunner().invoke(probe, [], obj={})
    assert result.exit_code == 15 and seen and seen[0].code == "validation"


def test_the_sdk_raises_the_typed_error(tmp_path):
    from av_sdk.exceptions import SDKError

    repo = Repo.init(tmp_path / "r")
    with pytest.raises(SDKError) as refused:
        repo.run_finish()
    assert refused.value.code == "validation"


class _Answer:
    def __init__(self, status, body):
        self.status_code, self._body, self.text = status, body, str(body)

    def json(self):
        return self._body


class _Registry:
    """A registry that answers every GET and POST with the same run."""

    server_url = "http://reg"

    def __init__(self, status=200):
        self.asked, self.status = [], status
        self.session = self

    def server_available(self):
        return True

    def get(self, url, **kwargs):
        self.asked.append((url, kwargs.get("params")))
        return _Answer(self.status, {"id": "r1", "status": "completed", "runs": []})

    post = get


def test_list_show_and_stop_in_json(tmp_path, monkeypatch):
    registry = _Registry()
    monkeypatch.setattr("av_engine.remote.registry", lambda root: registry)
    monkeypatch.chdir(Repo.init(tmp_path / "r").path)
    assert _json("run", "list", "--status", "completed", "--kind", "meta")["data"] == {"runs": []}
    assert registry.asked[-1][1]["status"] == "completed" and registry.asked[-1][1]["kind"] == "meta"
    assert _json("run", "show", "r1")["data"]["id"] == "r1"
    assert _json("run", "stop", "r1", "--reason", "budget")["ok"]
    assert _json("run", "branch-policy", "show")["data"] == {}
    registry.status = 404
    assert "not found" in _json("run", "show", "r1")["error"]["message"]
    assert _json("run", "list")["data"] == {"runs": []}


def _json(*args) -> dict:
    return json.loads(CliRunner().invoke(cli, ["--output", "json", *args]).output)


def test_a_confirmed_replay_installs(tmp_path, monkeypatch):
    monkeypatch.chdir(Repo.init(tmp_path / "r").path)
    assert _json("env", "snapshot")["ok"]
    called = []
    monkeypatch.setattr(env_service, "_resolve_pip_invocation", lambda *a: (["pip"], "a place"))
    monkeypatch.setattr("subprocess.call", lambda command: called.append(command) or 0)
    result = CliRunner().invoke(cli, ["env", "replay", "--execute"], input="y\n")
    assert result.exit_code == 0 and called and "reproduced into a place" in result.output, result.output


@pytest.mark.parametrize("values, minimize, reason", [
    ([1.0, float("nan")], True, "nan"), ([], True, None), (["a"], True, None),
    ([1.0, 9.0], True, "divergence"), ([9.0, -30.0], False, "divergence"),
    ([1.0, 1.0, 1.0], True, "plateau"), ([3.0, 2.0, 1.0], True, None),
])
def test_why_a_run_should_stop(values, minimize, reason):
    assert run_service.stop_reason(values, minimize, 2, 3.0) == reason


def test_a_sweep_spec_that_is_no_object_is_refused(tmp_path):
    root = Repo.init(tmp_path / "r").path
    with pytest.raises(AVError, match="must be an object"):
        operations.run(area.CREATE_SWEEP, contracts.CreateSweep("s", []), operations.Context(root=root))


@pytest.mark.parametrize("pin", ["--index-url=http://evil", "-r/etc/passwd", "numpy; rm -rf /", "numpy==1.0 --pre",
                                 "numpy==$(id)", "a\nRUN id", 7])
def test_a_pin_that_is_not_a_package_version_is_neither_rendered_nor_installed(pin, tmp_path, monkeypatch):
    monkeypatch.setattr("subprocess.call", lambda command: pytest.fail(f"ran {command}"))
    with pytest.raises(AVError, match="not a plain package version"):
        env_service.render_recipe({"freeze": [pin]}, dockerfile=True)
    with pytest.raises(AVError, match="not a plain package version"):
        operations.run(area.INSTALL, contracts.InstallRecipe((pin,), "id"), operations.Context(root=tmp_path))


def test_ordinary_pins_pass():
    pins = ["numpy==2.4.0", "torch==2.13.0+cu128", "uvicorn[standard]==0.54.0", "zope.interface==7.0", "requests"]
    assert env_service.pins_of({"freeze": pins}) == pins
    assert env_service.pins_of({"pins": {"numpy": "1.26.4"}}) == ["numpy==1.26.4"]
