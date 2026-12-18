"""Outbound requests to addresses a customer chose (webhooks, identity providers, own storage).

A name is resolved once, every address it has must be public, and the connection goes to the checked address,
so a name cannot answer differently the second time. Redirects are never followed."""
from __future__ import annotations

import asyncio
import ipaddress
import socket
from dataclasses import dataclass
from urllib.parse import urlsplit, urlunsplit

import httpx


class BlockedURL(ValueError):
    """An address this server must not call."""


@dataclass(frozen=True)
class Target:
    url: str
    scheme: str
    host: str
    port: int
    address: str


def is_public(address: str) -> bool:
    """False for private, loopback, link-local (cloud metadata), shared, reserved and multicast addresses."""
    ip = ipaddress.ip_address(address.split("%", 1)[0])
    mapped = getattr(ip, "ipv4_mapped", None) or getattr(ip, "sixtofour", None)
    if mapped is not None:
        ip = mapped
    return ip.is_global and not ip.is_multicast


def resolve(host: str, port: int) -> list[str]:
    return [info[4][0] for info in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)]


def check_url(url: str) -> Target:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise BlockedURL("url must be http(s)")
    if parts.username or parts.password:
        raise BlockedURL("url must not carry credentials")
    host = parts.hostname
    try:
        port = parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError:
        raise BlockedURL("url has an invalid port") from None
    if not host:
        raise BlockedURL("url has no host")
    try:
        addresses = resolve(host, port)
    except (OSError, UnicodeError):
        raise BlockedURL(f"cannot resolve '{host}'") from None
    if not addresses or not all(is_public(a) for a in addresses):
        raise BlockedURL(f"'{host}' points to a private or reserved address")
    return Target(url, parts.scheme, host, port, addresses[0])


def pinned(target: Target) -> tuple[str, dict, dict]:
    """The request URL with the checked address in place of the name, plus the Host header and TLS name."""
    parts = urlsplit(target.url)
    netloc = f"[{target.address}]" if ":" in target.address else target.address
    netloc = f"{netloc}:{target.port}"
    name = f"[{target.host}]" if ":" in target.host else target.host
    default = 443 if target.scheme == "https" else 80
    host_header = name if target.port == default else f"{name}:{target.port}"
    url = urlunsplit((parts.scheme, netloc, parts.path, parts.query, ""))
    return url, {"Host": host_header}, {"sni_hostname": target.host}


def _client() -> httpx.Client:
    return httpx.Client(follow_redirects=False, trust_env=False)


def send(method: str, url: str, *, timeout: float = 10, headers: dict | None = None, **kwargs) -> httpx.Response:
    """A guarded synchronous request; raises BlockedURL before anything is sent."""
    address_url, host_header, extensions = pinned(check_url(url))
    with _client() as client:
        response = client.request(method, address_url, headers={**(headers or {}), **host_header},
                                  extensions=extensions, timeout=timeout, **kwargs)
    response.request = httpx.Request(method, url)  # errors then name the caller's URL, not the pinned address
    return response


class GuardedClient:
    """The `get`/`post` subset of `httpx.AsyncClient` that identity-provider calls use, guarded."""

    async def __aenter__(self) -> "GuardedClient":
        return self

    async def __aexit__(self, *exc) -> None:
        return None

    async def get(self, url: str, **kwargs) -> httpx.Response:
        return await asyncio.to_thread(send, "GET", url, **kwargs)

    async def post(self, url: str, **kwargs) -> httpx.Response:
        return await asyncio.to_thread(send, "POST", url, **kwargs)
