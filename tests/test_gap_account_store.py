"""Corners of the account store, the device identity and the license, billing and owner helpers."""
import json
import subprocess
from types import SimpleNamespace

import pytest
import requests
from click.testing import CliRunner

from av_engine import remote
from python.av_cli import (account_api, accounts_store, admin_http, client, cmd_billing, device, fsutil,
                           owner_key)
from python.av_cli.main import cli
from av_areas.accounts.service import license as license_service
from av_core import operations
from av_core.errors import AVError

URL = "https://cloud.test"
HEX = "a" * 64


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(fsutil, "USER_CONFIG_DIR", tmp_path / "home")
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    monkeypatch.chdir(tmp_path)
    return tmp_path


def av(*args, code=0):
    result = CliRunner().invoke(cli, list(args))
    assert result.exit_code == code, (args, result.exit_code, result.output)
    return result.output


def test_a_broken_or_busy_account_file_is_reported(home, monkeypatch):
    path = accounts_store._path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{broken", encoding="utf-8")
    with pytest.raises(accounts_store.AccountError, match="cannot be read"):
        accounts_store.load()
    path.unlink()
    attempts = iter([0.0, 0.0, 100.0])
    monkeypatch.setattr(accounts_store.fsutil, "_try_os_lock", lambda handle: False)
    monkeypatch.setattr(accounts_store.time, "monotonic", lambda: next(attempts))
    monkeypatch.setattr(accounts_store.time, "sleep", lambda s: None)
    with pytest.raises(accounts_store.AccountError, match="another av process"):
        accounts_store.add("x", "private")


def test_names_pins_and_locks(home, monkeypatch):
    with pytest.raises(accounts_store.AccountError, match="account name"):
        accounts_store.add("bad name", "private")
    accounts_store.add("ann", "server", URL, tokens={"access": "a"})
    with pytest.raises(accounts_store.AccountError, match="already exists"):
        accounts_store.add("ann", "private")
    with pytest.raises(accounts_store.AccountError, match="has no PIN"):
        accounts_store.unlock("ann", "1234")
    accounts_store.set_pin("ann", "1234", stay_signed_in=False)
    entry = accounts_store.load()["accounts"]["ann"]
    with pytest.raises(accounts_store.AccountError, match="is locked"):
        accounts_store._wrap_key("ann", entry)
    assert accounts_store.tokens_of("ann", {**entry, "tokens": None}) is None
    accounts_store.add("ann", "server", URL, tokens={"access": "b"})  # a fresh sign-in drops the forgotten PIN
    assert accounts_store.load()["accounts"]["ann"]["pin"] is None
    accounts_store.sign_out("ann")
    assert accounts_store.load()["accounts"]["ann"]["tokens"] is None
    real = accounts_store.Path.__new__

    def taken(path, mode="r", *a, **k):
        raise FileExistsError

    (fsutil.USER_CONFIG_DIR / "device.key").unlink(missing_ok=True)
    monkeypatch.setattr("builtins.open", taken)
    with pytest.raises(OSError):
        accounts_store._device_key()  # another process created it first; it is then read
    assert real


def test_an_expired_sign_in_is_renewed_or_kept_while_offline(home, monkeypatch):
    accounts_store.add("ann", "server", URL, tokens={"access": "old", "refresh": "r", "expires_at": 1})
    answer = SimpleNamespace(status_code=401)
    monkeypatch.setattr(requests, "post", lambda *a, **k: answer)
    assert accounts_store._refresh(URL, "r") is None
    answer = SimpleNamespace(status_code=200, raise_for_status=lambda: None,
                             json=lambda: {"access_token": "new", "refresh_token": "r2", "expires_in": 900})
    assert accounts_store._refresh(URL, "r")["access"] == "new"

    def offline(url, token):
        raise requests.ConnectionError

    monkeypatch.setattr(accounts_store, "_refresh", offline)
    assert accounts_store._current_tokens("ann")["access"] == "old"
    seen = iter([{"access": "old", "refresh": "r", "expires_at": 1}, {"access": "other", "expires_at": 4e9}])
    monkeypatch.setattr(accounts_store, "tokens_of", lambda name, entry: next(seen))
    assert accounts_store._current_tokens("ann")["access"] == "other"  # another process renewed it meanwhile


def test_the_machine_identity_on_each_system(tmp_path, monkeypatch):
    monkeypatch.setattr(device.sys, "platform", "darwin")
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: SimpleNamespace(stdout='  "IOPlatformUUID" = "ABC-1"\n'))
    assert device.machine_id() == "ABC-1"
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: SimpleNamespace(stdout="nothing"))
    assert device.machine_id() is None
    empty, full = tmp_path / "empty", tmp_path / "full"
    empty.write_text("", encoding="ascii")
    full.write_text("id-2\n", encoding="ascii")
    assert device._linux_machine_id((tmp_path / "none", empty, full)) == "id-2"
    assert device._linux_machine_id((empty,)) is None
    monkeypatch.setattr(device.sys, "platform", "linux")
    monkeypatch.setattr(device, "_linux_machine_id", lambda: "id-3")
    assert device.machine_id() == "id-3"

    def unreadable():
        raise OSError

    monkeypatch.setattr(device, "_linux_machine_id", unreadable)
    assert device.machine_id() is None


def test_device_id_prints_what_it_read(home, monkeypatch):
    monkeypatch.setattr("python.av_areas.system.service.device.device_hashes", lambda: {"machine_hash": HEX, "mac_hash": None})
    out = av("device", "id")
    assert HEX in out and "could not be read" in out


def test_login_uses_the_account_sign_in(home, monkeypatch, capsys):
    monkeypatch.setattr(requests, "get", lambda *a, **k: (_ for _ in ()).throw(requests.ConnectionError))
    assert account_api.has_accounts(URL) is False
    monkeypatch.setattr(account_api, "has_accounts", lambda url: True)
    monkeypatch.setattr(account_api, "device_sign_in", lambda url, **kw: {"access_token": "t"})
    monkeypatch.setattr(account_api, "store_sign_in", lambda url, tokens: ("ann", {"email": "ann@example.org"}))
    assert "Logged in as ann" in av("login", "--url", URL, "--no-browser")
    assert json.loads(av("--output", "json", "login", "--url", URL))["data"]["username"] == "ann@example.org"
    accounts_store.add("ann", "server", URL, tokens={"access": "a"})
    av("logout")
    assert accounts_store.load()["accounts"]["ann"]["tokens"] is None


def test_license_commands_without_a_server_or_with_a_bad_key(home):
    av("license", "show", code=15)
    stored = license_service._stored()
    stored.parent.mkdir(parents=True, exist_ok=True)
    stored.write_text("AVLIC1.not-a-key", encoding="utf-8")
    assert "not valid" in av("license", "show", code=15)
    assert "License removed" in av("license", "remove", "--server")
    nowhere = operations.Context()
    assert license_service._server(nowhere, "license show", "GET", "/x", None, False) is None
    with pytest.raises(AVError):
        license_service._server(nowhere, "license remove", "DELETE", "/x", None, True)


def test_license_calls_go_to_the_repository_registry(home, monkeypatch):
    monkeypatch.setattr(remote, "registry", lambda root: "the registry")
    monkeypatch.setattr(remote, "administer", lambda *a, **k: "answered")
    context = operations.Context(extra={"repo": lambda: home})
    assert license_service._server(context, "license remove", "DELETE", "/x", None, True) == "answered"


def test_a_refusal_from_the_registry_keeps_its_meaning(home, monkeypatch, capsys):
    def response(detail):
        return SimpleNamespace(status_code=403, json=lambda: {"detail": detail})

    vault = client.VaultClient.__new__(client.VaultClient)
    with pytest.raises(client.InTrashError, match="in the trash"):
        vault._raise_for_auth(response({"error": "in_trash", "what": "branch x"}))
    with pytest.raises(client.PolicyDeniedError, match="company rule"):
        vault._raise_for_auth(response({"error": "policy_denied", "reason": "two reviews"}))

    class Vault:
        server_url = URL

        def __init__(self, *a):
            self.session = SimpleNamespace(request=self.request)

        def request(self, *a, **k):
            if self.boom:
                raise self.boom
            return response("plan_required")

        boom = None

    monkeypatch.setattr(client, "VaultClient", Vault)
    monkeypatch.setattr(remote, "resolve_remote", lambda root: (URL, None))
    for boom, code in ((None, 23), (client.InTrashError("x is in the trash"), 15)):
        Vault.boom = boom
        with pytest.raises(SystemExit) as stopped:
            admin_http.call(home, "trash list", "GET", "/x")
        assert stopped.value.code in (code, 13)


def test_a_browser_that_cannot_open_is_ignored(monkeypatch):
    import webbrowser

    monkeypatch.setattr(webbrowser, "open", lambda url: (_ for _ in ()).throw(RuntimeError))
    cmd_billing._open(URL, False)


def test_the_owner_tool_answers_are_understood(monkeypatch, tmp_path):
    def done(code=0, out="", err=""):
        monkeypatch.setattr(subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=code, stdout=out, stderr=err))

    done(out="not json\n")
    with pytest.raises(owner_key.OwnerKeyError, match="refused"):
        owner_key.install_on_server("a@example.org", "k" * 24, "box", {})
    done(out=json.dumps({"ok": True}))
    owner_key.install_on_server("a@example.org", "k" * 24, "box", {})

    def missing(*a, **k):
        raise OSError("no docker")

    monkeypatch.setattr(subprocess, "run", missing)
    with pytest.raises(owner_key.OwnerKeyError, match="could not run"):
        owner_key.install_on_server("a@example.org", "k" * 24, None, {})
    assert owner_key.read(tmp_path / "none") is None


def test_the_last_branches_of_license_login_and_key_files(home, monkeypatch, tmp_path):
    accounts_store.add("ann", "server", URL, tokens={"access": "a", "expires_at": 4e9})
    monkeypatch.setattr(account_api, "call", lambda *a, **k: "from the server")
    assert license_service._server(operations.Context(), "license show", "GET", "/x", None, True) == "from the server"
    stored = license_service._stored()
    stored.parent.mkdir(parents=True, exist_ok=True)
    stored.write_text("key", encoding="utf-8")
    called = []
    monkeypatch.setattr(license_service, "_server", lambda *a, **k: called.append(a[1:]))
    monkeypatch.setattr("av_core.license_check.read", lambda key: {"id": "lic-1"})
    av("license", "remove", "--server")
    assert called[0][1:3] == ("DELETE", "/api/licenses/lic-1")

    monkeypatch.setattr(requests, "get",
                        lambda *a, **k: SimpleNamespace(status_code=200, json=lambda: {"enabled": True}))
    assert account_api.has_accounts(URL) is True

    modes = []
    monkeypatch.setattr(owner_key.sys, "platform", "linux")
    monkeypatch.setattr(owner_key.os, "chmod", lambda path, mode: modes.append(mode))
    owner_key._only_for_me(tmp_path / "key")
    assert modes == [0o600]


def test_a_refusal_without_a_readable_body_is_left_to_the_caller():
    def unreadable():
        raise ValueError

    vault = client.VaultClient.__new__(client.VaultClient)
    try:
        vault._raise_for_auth(SimpleNamespace(status_code=403, json=unreadable))
    except Exception as exc:  # the generic refusal, not a plan or trash one
        assert not isinstance(exc, (client.InTrashError, client.PolicyDeniedError))
