"""Calls to a service the operator set the server up to use, such as a payment provider.

The addresses are written in the code, never typed by a user, so the private-address check of `endpoint` is not needed
here. What holds: HTTPS only, no redirects and a time limit. The other names let a test stand in for the provider."""
from __future__ import annotations

from typing import Any

import httpx

AsyncBaseTransport = httpx.AsyncBaseTransport
HTTPError = httpx.HTTPError
MockTransport = httpx.MockTransport
Request = httpx.Request
Response = httpx.Response
TIMEOUT = 20.0


async def request(method: str, url: str, *, transport: AsyncBaseTransport | None = None, **kwargs: Any) -> Response:
    if not url.startswith("https://"):
        raise ValueError(f"a provider is reached over HTTPS only, not {url.split(':', 1)[0]!r}")
    async with httpx.AsyncClient(transport=transport, timeout=TIMEOUT, follow_redirects=False) as client:
        return await client.request(method, url, **kwargs)
