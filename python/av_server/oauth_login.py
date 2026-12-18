"""GitHub and Google sign-in: authorization code with state and PKCE. Off until the client id and secret are set."""
from __future__ import annotations

import base64
import hashlib
import os
import secrets
from dataclasses import dataclass
from urllib.parse import urlencode

import httpx


@dataclass(frozen=True)
class Provider:
    name: str
    authorize_url: str
    token_url: str
    scope: str

    @property
    def client_id(self) -> str:
        return os.environ.get(f"AV_{self.name.upper()}_CLIENT_ID", "")

    @property
    def client_secret(self) -> str:
        return os.environ.get(f"AV_{self.name.upper()}_CLIENT_SECRET", "")

    @property
    def enabled(self) -> bool:
        return bool(self.client_id and self.client_secret)


PROVIDERS = {
    "github": Provider("github", "https://github.com/login/oauth/authorize", "https://github.com/login/oauth/access_token",
                       "read:user user:email"),
    "google": Provider("google", "https://accounts.google.com/o/oauth2/v2/auth", "https://oauth2.googleapis.com/token",
                       "openid email"),
}


class OAuthError(RuntimeError):
    """The provider refused the sign-in, or gave no verified address."""


def enabled_providers() -> list[str]:
    return [name for name, provider in PROVIDERS.items() if provider.enabled]


def pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode()).digest()
    return verifier, base64.urlsafe_b64encode(digest).decode().rstrip("=")


def authorize_url(provider: Provider, redirect_uri: str, state: str, challenge: str) -> str:
    return provider.authorize_url + "?" + urlencode({
        "client_id": provider.client_id, "redirect_uri": redirect_uri, "response_type": "code", "scope": provider.scope,
        "state": state, "code_challenge": challenge, "code_challenge_method": "S256"})


async def identify(provider: Provider, code: str, verifier: str, redirect_uri: str,
                   client: httpx.AsyncClient | None = None) -> tuple[str, str]:
    """(subject, verified email) for an authorization code."""
    own = client is None
    client = client or httpx.AsyncClient(timeout=15, follow_redirects=False)
    try:
        token = (await client.post(provider.token_url, headers={"Accept": "application/json"}, data={
            "client_id": provider.client_id, "client_secret": provider.client_secret, "code": code,
            "code_verifier": verifier, "redirect_uri": redirect_uri, "grant_type": "authorization_code",
        })).json().get("access_token")
        if not token:
            raise OAuthError("the provider did not accept the code")
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
        if provider.name == "google":
            info = (await client.get("https://openidconnect.googleapis.com/v1/userinfo", headers=headers)).json()
            if info.get("email_verified") is not True or not info.get("sub") or not info.get("email"):
                raise OAuthError("this Google address is not verified")
            return str(info["sub"]), info["email"].lower()
        user = (await client.get("https://api.github.com/user", headers=headers)).json()
        emails = (await client.get("https://api.github.com/user/emails", headers=headers)).json()
        primary = next((e["email"] for e in emails if isinstance(e, dict) and e.get("primary") and e.get("verified")), None)
        if not user.get("id") or not primary:
            raise OAuthError("this GitHub account has no verified primary address")
        return str(user["id"]), primary.lower()
    finally:
        if own:
            await client.aclose()
