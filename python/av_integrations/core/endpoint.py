"""Which addresses a data source or an adapter may call, and how a refusal is reported."""
from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlsplit

from av_core.netaddress import is_public


class SourceError(Exception):
    """`reason`: not_found, changed, conflict, denied, unavailable, invalid, read_only or private_address."""

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason


def check_endpoint(url: str, allow_private: bool, with_credentials: bool) -> None:
    """Refuses internal addresses unless asked for, and credentials over plain HTTP to another computer."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise SourceError("invalid", f"'{url}' is not an http(s) address")
    if parts.username or parts.password:
        raise SourceError("invalid", "an address must not carry a user name or password")
    try:
        found = [str(i[4][0]) for i in socket.getaddrinfo(parts.hostname, parts.port or 443, type=socket.SOCK_STREAM)]
    except (OSError, ValueError, UnicodeError) as exc:
        raise SourceError("unavailable", f"cannot resolve '{parts.hostname}': {exc}") from exc
    loopback = all(ipaddress.ip_address(a.split("%", 1)[0]).is_loopback for a in found)
    if not allow_private and not all(is_public(a) for a in found):
        raise SourceError("private_address", f"'{parts.hostname}' is an internal address: add --allow-private if you mean it")
    if with_credentials and parts.scheme == "http" and not loopback:
        raise SourceError("invalid", "credentials are never sent over plain HTTP: use https")
