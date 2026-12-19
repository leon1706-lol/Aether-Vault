"""Path, redirect and error-text hardening in the server (CodeQL findings)."""
import os
import tempfile

os.environ.setdefault("AV_DATA_DIR", tempfile.mkdtemp(prefix="av-hardening-"))

import pytest  # noqa: E402

from python.av_server.sso_common import safe_redirect_target, same_origin_target as _same_origin_target  # noqa: E402
from python.av_server.storage import CASStorage  # noqa: E402

WEB = "http://localhost:3000"


@pytest.mark.parametrize("state", [
    "https://evil.example/x", "//evil.example", "/\\evil.example", "javascript:alert(1)",
    "http://localhost:3001/", "https://localhost:3000/", "", None, "relative/no-slash", "http://localhost:3000\\@evil.example",
])
def test_relay_state_off_origin_is_refused(state):
    assert _same_origin_target(state, WEB) is False


@pytest.mark.parametrize("state", ["/dashboard?x=1", "http://localhost:3000/runs", "http://localhost:3000"])
def test_relay_state_on_origin_is_kept(state):
    assert _same_origin_target(state, WEB) is True


@pytest.mark.parametrize("state, expected", [
    ("/account?x=1", f"{WEB}/account"),
    ("/run/abc?x=1", f"{WEB}/run"),
    ("/dashboard?x=1", f"{WEB}/"),
    ("http://localhost:3000/admin", f"{WEB}/admin"),
    ("http://localhost:3000", f"{WEB}/"),
    ("https://evil.example/x", f"{WEB}/"),
    ("//evil.example", f"{WEB}/"),
    (None, f"{WEB}/"),
])
def test_safe_redirect_target_is_always_built_on_the_web_ui_origin(state, expected):
    assert safe_redirect_target(state, WEB + "/") == expected


def test_object_paths_reject_anything_but_a_sha256(tmp_path):
    cas = CASStorage(tmp_path)
    good = "ab" + "c" * 62
    assert cas._object_path(good).name == "c" * 62
    for bad in ("../" + "a" * 61, "A" * 64, "a" * 63, "", "a" * 64 + "x"):
        with pytest.raises(ValueError):
            cas._object_path(bad)
    assert cas._object_path(good, "tenant-1").parent.parent.name == "tenant-1"
    for bad_tenant in ("..", "a/b", "", "x" * 65, "a\\b"):
        with pytest.raises(ValueError):
            cas._object_path(good, bad_tenant)


# ---- T6: payload caps are configurable inside hard bounds ------------------------------

def test_payload_caps_read_the_environment_within_hard_bounds(monkeypatch):
    from python.av_server.server import _env_cap

    monkeypatch.delenv("AV_MAX_METRICS", raising=False)
    assert _env_cap("AV_MAX_METRICS", 1_000, 10_000) == 1_000
    monkeypatch.setenv("AV_MAX_METRICS", "2500")
    assert _env_cap("AV_MAX_METRICS", 1_000, 10_000) == 2_500
    monkeypatch.setenv("AV_MAX_METRICS", "999999")
    assert _env_cap("AV_MAX_METRICS", 1_000, 10_000) == 10_000
    monkeypatch.setenv("AV_MAX_METRICS", "0")
    assert _env_cap("AV_MAX_METRICS", 1_000, 10_000) == 1
    monkeypatch.setenv("AV_MAX_METRICS", "  ")
    assert _env_cap("AV_MAX_METRICS", 1_000, 10_000) == 1_000
    monkeypatch.setenv("AV_MAX_METRICS", "lots")
    with pytest.raises(ValueError):
        _env_cap("AV_MAX_METRICS", 1_000, 10_000)
