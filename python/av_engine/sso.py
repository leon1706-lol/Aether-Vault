"""The web access to a registry's own sign-in: its identity providers, the device-code flow and "who am I"."""
from __future__ import annotations

import time

from av_core.errors import AVError
from av_engine import transport


def _unreachable(message: str) -> AVError:
    return AVError("unreachable_queued", message)


def oidc_providers(url: str) -> list[dict] | None:
    """The OIDC providers a registry offers, or None when it does not say."""
    import requests

    try:
        resp = requests.get(f"{url}/api/sso-providers", timeout=10)
    except Exception as exc:
        raise _unreachable(f"Could not reach {url} to list SSO providers.") from exc
    if resp.status_code != 200:
        return None
    return [p for p in resp.json().get("providers", []) if p.get("kind") == "oidc"]


def device_code(url: str, provider_id: str | None) -> dict:
    import requests

    try:
        resp = requests.post(f"{url}/api/auth/device/code", json={"provider_id": provider_id}, timeout=10)
    except Exception as exc:
        raise _unreachable(f"Could not reach {url} to start login.") from exc
    if resp.status_code == 404:
        raise AVError("validation", f"No such SSO provider {provider_id!r}.")
    if resp.status_code != 200:
        raise AVError("validation", f"Could not start device login: HTTP {resp.status_code} {resp.text[:200]}")
    return resp.json()


def wait_for_token(url: str, device: dict) -> str | None:
    """Asks until the person has approved the code; None when the code ran out first."""
    import requests

    deadline = time.time() + device.get("expires_in", 600)
    while time.time() < deadline:
        time.sleep(device.get("interval", 5))
        try:
            resp = requests.post(f"{url}/api/auth/device/token", json={"device_code": device["device_code"]}, timeout=10)
        except Exception:
            continue
        if resp.status_code == 200:
            return resp.json()["access_token"]
        # "authorization_pending" is the normal answer while waiting; only an expired code ends the wait early
        detail = resp.json().get("detail", {}) if resp.headers.get("content-type", "").startswith("application/json") else {}
        if isinstance(detail, dict) and detail.get("error") == "expired_token":
            break
    return None


def identity(url: str, token: str) -> dict:
    """Who a fresh session belongs to; empty when the registry does not say."""
    import requests

    transport.check(url)
    resp = requests.get(f"{url}/api/auth/whoami", headers={"Authorization": f"Bearer {token}"}, timeout=10)
    return resp.json() if resp.status_code == 200 else {}


def whoami(url: str, token: str | None) -> dict:
    import requests

    transport.check(url, token)
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        resp = requests.get(f"{url}/api/auth/whoami", headers=headers, timeout=10)
    except Exception as exc:
        raise _unreachable(f"Could not reach {url}.") from exc
    if resp.status_code != 200:
        raise AVError("validation", f"whoami failed: HTTP {resp.status_code} {resp.text[:200]}")
    return resp.json()
