"""Discovery against answers shaped like each service's documentation, and a bucket that is a fake."""
from __future__ import annotations

import json
import sys
from types import SimpleNamespace

import pytest
from click.testing import CliRunner

from av_engine import fsutil
from av_engine import accounts_store
from av_integrations import remotes_io
from av_areas.integrations.command import migrate_org as cmd_migrate_org
from av_cli.main import cli
from av_integrations.migration import discover
from av_plugin_sdk.errors import NotFound, Unsupported


class Fake:
    """Stands in for `Http`: answers by path, and records what was asked and with which headers."""

    def __init__(self, answers):
        self.answers, self.asked = answers, []

    def __call__(self, base, headers=None, allow_private=False):
        self.base, self.headers = base, headers or {}
        return self

    def pages(self, path, params=None):
        self.asked.append((path, params))
        if path not in self.answers:
            raise NotFound(path)
        yield from self.answers[path]

    def request(self, method, path, json=None):
        self.asked.append((method, path, dict(json)))
        answer = self.answers[path].pop(0)
        return SimpleNamespace(json=lambda: answer)


def run(address, answers, url="", secret="", **extra):
    fake = Fake(answers)
    hosts = []

    def give(host):
        hosts.append(host)
        return secret

    return discover.discover(address, discover.Target(url, give, http=fake)), fake, hosts


def test_github_organisation_and_person():
    repo = {"clone_url": "https://github.com/o/r.git", "full_name": "o/r", "size": 3, "archived": False}
    rows, fake, hosts = run("github:o", {"orgs/o/repos": [[repo], [repo]]}, secret="t")
    assert [r["source"] for r in rows] == ["https://github.com/o/r.git"] * 2 and rows[0]["bytes"] == 3072
    assert fake.headers == {"Authorization": "Bearer t"} and hosts == ["api.github.com"]
    rows, fake, _ = run("github:me", {"users/me/repos": [[repo]]})
    assert len(rows) == 1 and fake.headers == {}


def test_gitlab_group_with_subgroups():
    project = {"http_url_to_repo": "https://git.example/g/s/p.git", "path_with_namespace": "g/s/p", "archived": True}
    rows, fake, hosts = run("gitlab:g/s", {"api/v4/groups/g%2Fs/projects": [[project]]}, url="https://git.example", secret="t")
    assert rows[0]["archived"] and fake.headers == {"PRIVATE-TOKEN": "t"} and hosts == ["git.example"]
    assert fake.asked[0][1]["include_subgroups"] == "true"


def test_hugging_face_models_datasets_and_spaces():
    rows, _, _ = run("huggingface:a", {"api/models": [[{"id": "a/m"}]], "api/datasets": [[{"id": "a/d"}]],
                                       "api/spaces": [[]]})
    assert [(r["source"], r["kind"]) for r in rows] == [("hf://a/m", "model"), ("hf://datasets/a/d", "dataset")]


def test_mlflow_pages_until_the_token_ends():
    pages = [{"experiments": [{"name": "one"}], "next_page_token": "x"}, {"experiments": [{"name": "two"}], "next_page_token": "x"}]
    rows, fake, _ = run("mlflow+https://ml.example", {"api/2.0/mlflow/experiments/search": pages})
    assert [r["select"] for r in rows] == ["one", "two"] and rows[0]["source"] == "mlflow+https://ml.example"
    assert fake.asked[1][2]["page_token"] == "x"


def test_clearml_pages_by_size():
    full = {"data": {"projects": [{"name": f"p{i}"} for i in range(500)]}}
    rows, fake, _ = run("clearml:", {"projects.get_all": [full, {"projects": []}]}, url="https://api.clear.example",
                        secret="a:b")
    assert len(rows) == 500 and fake.asked[1][2]["page"] == 1 and fake.headers["Authorization"].startswith("Basic ")
    with pytest.raises(Unsupported, match="connection"):
        run("clearml:", {})


def test_wandb_projects(monkeypatch):
    seen = {}

    class Api:
        def __init__(self, **options):
            seen.update(options)

        def projects(self, entity):
            return [SimpleNamespace(name="p")]

    monkeypatch.setitem(sys.modules, "wandb", SimpleNamespace(Api=Api))
    rows, _, hosts = run("wandb:team", {}, url="https://wandb.example", secret="k")
    assert rows[0]["source"] == "wandb://team/p" and hosts == ["wandb.example"]
    assert seen == {"api_key": "k", "overrides": {"base_url": "https://wandb.example"}}
    seen.clear()
    run("wandb:team", {})
    assert seen == {}
    monkeypatch.setitem(sys.modules, "wandb", None)
    with pytest.raises(Unsupported, match="migrate-wandb"):
        run("wandb:team", {})


def test_bucket_folders(monkeypatch):
    seen = {}

    def open_source(address, allow_private, environment):
        seen["secret"] = environment.get("AWS_SECRET_ACCESS_KEY")
        if address == "s3://no":
            raise remotes_io.SourceError("denied", "no access")
        entries = [SimpleNamespace(path=p, size=s) for p, s in (("a/1", 5), ("a/2", 7), ("readme", 1))]
        return SimpleNamespace(entries=lambda: entries)

    monkeypatch.setattr(remotes_io, "open_source", open_source)
    rows, _, _ = run("s3://b/", {}, secret="sk")
    assert [(r["source"], r["kind"], r["bytes"]) for r in rows] == [("s3://b/a/", "folder", 12), ("s3://b/readme", "file", 1)]
    assert seen["secret"] == "sk"
    with pytest.raises(Unsupported, match="no access"):
        run("s3://no", {})


def test_what_is_not_an_address_and_too_much(monkeypatch):
    for address in ("svn:x", "github:", "nonsense"):
        with pytest.raises(Unsupported, match="discover takes"):
            run(address, {})
    monkeypatch.setattr(discover, "MOST", 1)
    with pytest.raises(Unsupported, match="more than 1"):
        run("huggingface:a", {"api/models": [[{"id": "1"}, {"id": "2"}]]})


def test_the_command(tmp_path, monkeypatch):
    monkeypatch.setattr(fsutil, "USER_CONFIG_DIR", tmp_path / "user")
    seen = []

    def fake(address, target):
        seen.append((address, target.url, target.secret("api.github.com")))
        return [{"source": "s", "name": "n", "kind": "git", "bytes": 2_000_000_000}]

    monkeypatch.setattr(discover, "discover", fake)
    monkeypatch.setenv("TOKEN_FOR_TEST", "made-up")
    accounts_store.add_connection("gh", "github", "https://api.github.com", reference="env:TOKEN_FOR_TEST")
    runner = CliRunner()
    said = runner.invoke(cli, ["migrate", "org", "discover", "github:o", "--connection", "gh"])
    assert said.exit_code == 0, said.output
    assert "1 found, 2.00 GB" in said.output and seen == [("github:o", "https://api.github.com", "made-up")]
    data = json.loads(runner.invoke(cli, ["--output", "json", "migrate", "org", "discover", "github:o"]).output)["data"]
    assert data["bytes"] == 2_000_000_000 and seen[1][2] == ""
    monkeypatch.undo()
    monkeypatch.setattr(fsutil, "USER_CONFIG_DIR", tmp_path / "user")
    for arguments, text in ((["svn:x"], "discover takes"), (["github:o", "--connection", "none"], "no connection")):
        result = runner.invoke(cli, ["migrate", "org", "discover", *arguments])
        assert result.exit_code != 0 and text in result.output
    assert cmd_migrate_org.discover_command.name == "discover"


def test_sagemaker_and_vertex_list_what_a_job_can_take(monkeypatch):
    from av_integrations.adapters import cloudml

    monkeypatch.setattr(cloudml.SageMakerSource, "holdings", lambda self: iter([("model", "bert")]))
    monkeypatch.setattr(cloudml.VertexSource, "holdings", lambda self: iter([("experiment", "tune")]))
    for address, kind, name in (("sagemaker://eu-west-1", "model", "bert"),
                                ("vertex://my-project/europe-west4", "experiment", "tune")):
        row, = discover.discover(address, discover.Target(allow_private=True))
        assert (row["source"], row["kind"], row["name"], row["select"]) == (address, kind, name, name)


@pytest.mark.parametrize("address,url", [
    ("databricks+https://dbc.example.invalid", "https://dbc.example.invalid"),
    ("azureml://eu.api.azureml.ms/mlflow/v1.0/x", "https://eu.api.azureml.ms/mlflow/v1.0/x")])
def test_a_workspace_is_listed_with_its_experiments(monkeypatch, address, url):
    def experiments(where, target):
        assert where == "mlflow+" + url
        yield discover._row("elsewhere", "train", "experiment", select="train")

    monkeypatch.setattr(discover, "_mlflow", experiments)
    whole, one = discover.discover(address, discover.Target())
    assert whole["kind"] == "workspace" and (one["source"], one["select"]) == (address, "train")
