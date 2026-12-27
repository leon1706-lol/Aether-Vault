"""Which addresses anyone can reach: one rule for the server's outbound guard and the CLI's data sources."""
from __future__ import annotations

import ipaddress


def is_public(address: str) -> bool:
    """False for private, loopback, link-local (cloud metadata), shared, reserved and multicast addresses."""
    ip = ipaddress.ip_address(address.split("%", 1)[0])
    mapped = getattr(ip, "ipv4_mapped", None) or getattr(ip, "sixtofour", None)
    if mapped is not None:
        ip = mapped
    return ip.is_global and not ip.is_multicast
