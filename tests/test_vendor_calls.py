"""`av_integrations.core.vendor`: calls to a provider the operator set up."""
import asyncio

import pytest

from av_integrations.core import vendor


def test_only_https_and_no_redirect_is_followed():
    seen = []

    def answer(request: vendor.Request) -> vendor.Response:
        seen.append(str(request.url))
        return vendor.Response(302, headers={"location": "https://elsewhere.example/"})

    transport = vendor.MockTransport(answer)
    response = asyncio.run(vendor.request("GET", "https://api.example.com/v1/a", transport=transport))
    assert response.status_code == 302 and seen == ["https://api.example.com/v1/a"]
    with pytest.raises(ValueError, match="HTTPS only"):
        asyncio.run(vendor.request("GET", "http://api.example.com/v1/a", transport=transport))
    assert len(seen) == 1
