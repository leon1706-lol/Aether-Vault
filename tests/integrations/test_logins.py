"""Other tools' sign-ins: found without being read out, sent only to their own address, taken only when asked."""
from __future__ import annotations

import base64
import json
import subprocess
from types import SimpleNamespace

import pytest
from click.testing import CliRunner

from av_engine import fsutil
from av_engine import logins
from av_engine import accounts_store
from av_areas.integrations.command import connection as cmd_connection
from av_integrations.migration import engine
from av_cli.main import cli

SECRET = "made-up-value"
REAL_HOME, REAL_CONFIG = logins._home, logins._config


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(logins, "_home", lambda: tmp_path / "home")
    monkeypatch.setattr(fsutil, "USER_CONFIG_DIR", tmp_path / "av")
    monkeypatch.setattr(accounts_store.fsutil, "USER_CONFIG_DIR", tmp_path / "av")
    for name in ("HF_TOKEN", "HF_HOME", "WANDB_API_KEY", "KAGGLE_CONFIG_DIR", "DOCKER_CONFIG", "GITLAB_HOST",
                 "AWS_SHARED_CREDENTIALS_FILE", "CI"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("APPDATA", str(tmp_path / "home" / "roaming"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "home" / "local"))
    monkeypatch.setattr(logins.shutil, "which", lambda name: None)
    monkeypatch.chdir(tmp_path)
    (tmp_path / "home").mkdir()
    return tmp_path / "home"


def put(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def av(*args, code=0, **kwargs):
    result = CliRunner().invoke(cli, list(args), **kwargs)
    assert result.exit_code == code, result.output
    return result.output


def everything(home, tmp_path, monkeypatch):
    put(home / ".cache" / "huggingface" / "token", SECRET)
    put(home / "_netrc", f"machine api.wandb.ai login user password {SECRET}\n")
    put(home / ".kaggle" / "kaggle.json", json.dumps({"username": "u", "key": SECRET}))
    put(home / ".aws" / "credentials", "[work]\naws_access_key_id = a\naws_secret_access_key = b\n")
    put(home / ".docker" / "config.json", json.dumps({"auths": {
        "registry.example:5000": {"auth": base64.b64encode(f"u:{SECRET}".encode()).decode()},
        "https://index.docker.io/v1/": {}}, "credsStore": "fake"}))
    put(tmp_path / ".dvc" / "config.local",
        f"['remote \"store\"']\n    access_key_id = AKIA\n    secret_access_key = {SECRET}\n")
    for folder in ((home / "roaming" / "GitHub CLI"), (home / ".config" / "gh")):
        put(folder / "hosts.yml", "github.com: {}\n")
    for folder in ((home / "local" / "glab-cli"), (home / ".config" / "glab-cli")):
        put(folder / "config.yml", "hosts: {}\n")
    for folder in ((home / "roaming" / "gcloud"), (home / ".config" / "gcloud")):
        folder.mkdir(parents=True)
    put(home / ".azure" / "azureProfile.json", "{}")
    monkeypatch.setattr(logins.shutil, "which", lambda name: name)


def test_where_tools_keep_their_files(monkeypatch, tmp_path):
    assert REAL_HOME() == logins.Path.home()
    monkeypatch.setattr(logins, "os", SimpleNamespace(name="posix", environ={}))
    assert REAL_CONFIG(".config", "gh", windows="APPDATA/gh") == logins._home() / ".config" / "gh"
    monkeypatch.setattr(logins, "os", SimpleNamespace(name="nt", environ={"APPDATA": str(tmp_path)}))
    assert REAL_CONFIG(".config", windows="APPDATA/gh") == tmp_path / "gh"


def test_a_docker_entry_without_a_secret(home):
    put(home / ".docker" / "config.json", json.dumps({"auths": {"other.example": {}, "r.example": {}}}))
    with pytest.raises(logins.LoginError, match="no sign-in for r.example"):
        logins.read("login:docker:r.example")
    put(home / "p" / ".dvc" / "config.local", "['remote \\\"half\\\"']\n    access_key_id = x\n")
    assert [login.name for login in logins.find(home / "p")] == ["docker-other.example", "docker-r.example"]


def test_nothing_on_a_new_pc():
    assert logins.find(None) == []
    assert "No sign-in" in av("connection", "import")


def test_what_is_found_holds_no_secret(home, tmp_path, monkeypatch):
    everything(home, tmp_path, monkeypatch)
    found = {login.name: login for login in logins.find(tmp_path)}
    assert set(found) == {"huggingface", "wandb", "kaggle", "github", "gitlab", "google", "azure", "aws-work",
                          "docker-registry.example-5000", "docker-registry-1.docker.io", "dvc-store"}
    assert SECRET not in repr(found)
    assert found["aws-work"].options == {"AWS_PROFILE": "work"} and not found["aws-work"].reference


def test_secrets_are_read_at_use(home, tmp_path, monkeypatch):
    everything(home, tmp_path, monkeypatch)
    found = {login.name: login for login in logins.find(tmp_path)}
    assert logins.read("login:huggingface") == SECRET
    assert logins.read("login:wandb") == SECRET
    assert logins.read("login:kaggle") == f"u:{SECRET}"
    assert logins.read(found["dvc-store"].reference) == SECRET
    assert logins.read("login:docker:registry.example:5000") == f"u:{SECRET}"
    monkeypatch.setenv("HF_TOKEN", "from-env")
    monkeypatch.setenv("WANDB_API_KEY", "key-env")
    assert (logins.read("login:huggingface"), logins.read("login:wandb")) == ("from-env", "key-env")


def test_secrets_of_other_programs(home, monkeypatch):
    monkeypatch.setattr(logins.shutil, "which", lambda name: name)
    ran = []

    def run(argv, **kwargs):
        ran.append(argv)
        out = json.dumps({"Username": "u", "Secret": "s"}) if argv[0].startswith("docker-credential") else "token\n"
        return SimpleNamespace(returncode=0, stdout=out)

    monkeypatch.setattr(logins.subprocess, "run", run)
    for reference in ("login:github", "login:gitlab:git.example", "login:gcloud", "login:azure"):
        assert logins.read(reference) == "token"
    assert ran[1] == ["glab", "config", "get", "token", "--host", "git.example"]
    put(home / ".docker" / "config.json", json.dumps({"auths": {"r.example": {}}, "credHelpers": {"r.example": "fake"}}))
    assert logins.read("login:docker:r.example") == "u:s"
    monkeypatch.setattr(logins.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=1, stdout=""))
    with pytest.raises(logins.LoginError, match="has no sign-in"):
        logins.read("login:github")
    with pytest.raises(logins.LoginError, match="no sign-in for r.example"):
        logins.read("login:docker:r.example")

    def broken(*_a, **_k):
        raise subprocess.TimeoutExpired("gh", 60)

    monkeypatch.setattr(logins.subprocess, "run", broken)
    with pytest.raises(logins.LoginError, match="did not run"):
        logins.read("login:github")
    monkeypatch.setattr(logins.shutil, "which", lambda name: None)
    with pytest.raises(logins.LoginError, match="gh is not installed"):
        logins.read("login:github")
    with pytest.raises(logins.LoginError, match="docker-credential-fake is not installed"):
        logins.read("login:docker:r.example")


def test_what_is_gone_or_damaged(home, tmp_path):
    for reference in ("login:huggingface", "login:wandb", "login:kaggle", f"login:dvc:r:{tmp_path / 'no'}"):
        with pytest.raises(logins.LoginError, match="is gone"):
            logins.read(reference)
    for reference in ("login:nothing", "login:docker", "login:gitlab"):
        with pytest.raises(logins.LoginError, match="names no sign-in"):
            logins.read(reference)
    put(home / ".docker" / "config.json", "[")
    put(home / ".netrc", "nonsense here")
    put(home / ".aws" / "credentials", "no section")
    put(home / ".kaggle" / "kaggle.json", "[]")
    put(tmp_path / ".dvc" / "config.local", "no section")
    assert logins.find(tmp_path) == []
    put(home / ".docker" / "config.json", "[]")
    put(home / ".netrc", "machine elsewhere login a password b\n")
    assert logins.find(tmp_path) == []


@pytest.mark.parametrize("reference,host,may", [
    ("login:huggingface", "huggingface.co", True), ("login:huggingface", "huggingface.co.evil.example", False),
    ("login:gcloud", "us-aiplatform.googleapis.com", True), ("login:gcloud", "googleapis.com.evil.example", False),
    ("login:azure", "westeurope.api.azureml.ms", True), ("login:github", "", True),
    ("login:gitlab:git.example", "git.example", True), ("login:gitlab:git.example", "gitlab.com", False),
    ("login:gitlab:git.example", "", False), ("login:docker:r.example:5000", "r.example", True),
    ("login:docker:r.example", "other.example", False), ("login:dvc:r:/p", "", True), ("login:dvc:r:/p", "s3.example", False),
])
def test_where_a_sign_in_may_go(reference, host, may):
    assert logins.allowed(reference, host) is may


def test_a_connection_never_sends_it_elsewhere(home):
    put(home / ".cache" / "huggingface" / "token", SECRET)
    accounts_store.add_connection("hf", "huggingface", "https://huggingface.co", reference="login:huggingface")
    assert accounts_store.connection_secret("hf") == SECRET
    with pytest.raises(accounts_store.AccountError, match="only used for its own"):
        accounts_store.connection_secret("hf", host="evil.example")
    with pytest.raises(accounts_store.AccountError, match="only used for its own"):
        accounts_store.add_connection("bad", "huggingface", "https://evil.example", reference="login:huggingface")
    with pytest.raises(accounts_store.AccountError, match="names no sign-in"):
        accounts_store.add_connection("worse", "x", reference="login:nothing")
    (home / ".cache" / "huggingface" / "token").unlink()
    with pytest.raises(accounts_store.AccountError, match="is gone"):
        accounts_store.connection_secret("hf")


def test_import_asks_once_for_each(home, monkeypatch):
    put(home / ".cache" / "huggingface" / "token", SECRET)
    put(home / ".netrc", f"machine api.wandb.ai login user password {SECRET}\n")
    assert "Nothing is taken without a question" in av("connection", "import")
    assert "not added" in av("connection", "import", "--list") and accounts_store.connections() == {}
    monkeypatch.setattr(cmd_connection, "_at_terminal", lambda: True)
    monkeypatch.setenv("CI", "true")
    assert "Nothing is taken without a question" in av("connection", "import")
    monkeypatch.delenv("CI")
    said = av("connection", "import", input="y\nn\n")
    assert "Use the Hugging Face sign-in on this PC?" in said and SECRET not in said
    assert list(accounts_store.connections()) == ["huggingface"]
    rows = json.loads(av("--output", "json", "connection", "import", "--use-login", "wandb"))["data"]["logins"]
    assert {r["name"]: (r["added"], r["already"]) for r in rows} == {"huggingface": (False, True), "wandb": (True, False)}
    assert "already a connection" in av("connection", "import")
    assert "no sign-in called" in av("connection", "import", "--use-login", "nope", code=15)


@pytest.mark.parametrize("name,location", [("mlflow", "mlflow+https://evil.example"), ("oci", "oci://evil.example/a/b"),
                                           ("databricks", "databricks+https://evil.example"),
                                           ("storage", "https://evil.example/files/")])
def test_a_borrowed_sign_in_never_goes_to_the_host_a_source_address_picks(home, name, location):
    accounts_store.add_connection("hf", "huggingface", "https://huggingface.co", reference="login:huggingface")
    with pytest.raises(engine.MigrationError, match="only used for its own tool's address, not evil.example"):
        engine.signed_in("hf", location, name)


def test_docker_hub_answers_to_its_three_names():
    for host in ("index.docker.io", "docker.io", "registry-1.docker.io"):
        assert logins.allowed("login:docker:index.docker.io", host)
    assert not logins.allowed("login:docker:index.docker.io", "evil.example")
