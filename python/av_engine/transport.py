"""Credentials never travel over plain http to another machine, unless that remote was opted in
(`av remote set-url NAME URL --allow-insecure-auth`, stored as `allow_insecure_auth` in `.av/config`)."""
from __future__ import annotations

#: Origins (scheme://host:port) a loaded repository config opted in.
_allowed: set[str] = set()


def _split(url: str):
    from urllib.parse import urlsplit  # lazy: every command imports this module

    return urlsplit(url)


def _origin(url: str) -> str:
    parts = _split(url)
    return f"{parts.scheme}://{parts.netloc}".lower()


def allow(url: str) -> None:
    _allowed.add(_origin(url))


def allow_from_config(cfg: dict) -> None:
    for url in insecure_remotes(cfg).values():
        allow(url)


def insecure_remotes(cfg: dict) -> dict[str, str]:
    """{name: url} of the remotes that may receive credentials over plain http."""
    out = {name: entry["url"] for name, entry in (cfg.get("remotes") or {}).items()
           if entry.get("allow_insecure_auth") and entry.get("url")}
    if cfg.get("allow_insecure_auth") and cfg.get("remote_url"):
        out["origin"] = cfg["remote_url"]
    return out


def is_loopback(host: str) -> bool:
    """`localhost`, 127.0.0.0/8, ::1, or a name whose every address is one of those."""
    import ipaddress

    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        pass
    import socket

    try:
        found = {info[4][0] for info in socket.getaddrinfo(host, None)}
    except (OSError, UnicodeError):
        return False
    return bool(found) and all(ipaddress.ip_address(a.split("%")[0]).is_loopback for a in found)


def refusal(url: str) -> str | None:
    """Why no credential may be sent to `url`, or None when it may."""
    parts = _split(url or "")
    if parts.scheme.lower() != "http" or _origin(url) in _allowed or is_loopback(parts.hostname or ""):
        return None
    return (f"Not sending your access token over plain http to {parts.hostname}: use https://, or allow it for this "
            f"remote with `av remote set-url NAME {url} --allow-insecure-auth`.")


def check(url: str, credential: object = True) -> None:
    """Raises `InsecureTransportError` when `credential` would travel in the clear."""
    from av_engine.exceptions import InsecureTransportError

    reason = refusal(url) if credential else None
    if reason:
        raise InsecureTransportError(reason)
