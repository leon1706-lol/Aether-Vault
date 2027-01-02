"""The one HTTP client of the adapters: timeouts, bounded retries with `Retry-After`, the private-address guard of
`endpoint`, no credential to another origin after a redirect, and bounded answers."""
from __future__ import annotations

import time
from collections.abc import Callable, Iterator, Mapping
from typing import Any, BinaryIO
from urllib.parse import urljoin, urlsplit

import requests

from av_integrations.core import endpoint
from av_plugin_sdk.errors import AuthError, Damaged, NotFound, PluginError, RateLimited, Unsupported

from .limits import DEFAULT, Limits, load_json
from .transfer import Throttle

TIMEOUT = 60.0
REDIRECTS = 5
ATTEMPTS = 5
MAX_WAIT = 300.0
CHUNK = 1024 * 1024


PACE: Throttle | None = None  # requests a second of the job a migration worker is running


#: host -> what its answers said about an interface being retired; the plan of a migration reports it
DEPRECATED: dict[str, str] = {}


def _note_retiring(host: str, headers: Mapping[str, str]) -> None:
    """The `Deprecation` (RFC 9745) and `Sunset` (RFC 8594) headers."""
    since, sunset = headers.get("Deprecation"), headers.get("Sunset")
    if since or sunset:
        DEPRECATED[host] = f"{host} says an interface in use is deprecated" + (f" and ends on {sunset}" if sunset else "")


def origin(url: str) -> tuple[str, str, int | None]:
    parts = urlsplit(url)
    return parts.scheme, (parts.hostname or "").lower(), parts.port or {"http": 80, "https": 443}.get(parts.scheme)


def retry_after(headers: Mapping[str, str]) -> float | None:
    """Seconds to wait, from `Retry-After` or the common quota headers."""
    for name in ("Retry-After", "X-RateLimit-Reset-After"):
        value = headers.get(name)
        if value:
            try:
                return max(0.0, float(value))
            except ValueError:
                pass
    reset = headers.get("X-RateLimit-Reset")
    if reset and headers.get("X-RateLimit-Remaining") == "0":
        try:
            return max(0.0, float(reset) - time.time())
        except ValueError:
            pass
    return None


def from_offset(answer: Any, offset: int) -> BinaryIO:
    """The body of a streamed answer to a request for `offset` onwards."""
    answer.raw.decode_content = True
    body: BinaryIO = answer.raw
    left = offset if answer.status_code != 206 else 0
    while left:
        skipped = body.read(min(left, CHUNK))
        if not skipped:
            break
        left -= len(skipped)
    return body


def stream_of(client: Any, path: str, offset: int = 0, **kwargs: Any) -> BinaryIO:
    """GET `path` as a file from `offset`, through any client with `request`."""
    headers = {**kwargs.pop("headers", {}), **({"Range": f"bytes={offset}-"} if offset else {})}
    return from_offset(client.request("GET", path, headers=headers, stream=True, **kwargs), offset)


class Http:
    retried = 0  # requests tried again by any client of this process; a run shows how many were its own

    def __init__(self, base_url: str = "", *, headers: Mapping[str, str] | None = None, allow_private: bool = False,
                 session: requests.Session | None = None, sleep: Callable[[float], None] = time.sleep,
                 limits: Limits = DEFAULT, challenge: Callable[[str], str | None] | None = None,
                 timeout: float = TIMEOUT, attempts: int = ATTEMPTS, max_wait: float = MAX_WAIT) -> None:
        self.base_url = base_url.rstrip("/") + "/" if base_url else ""
        self.headers = dict(headers or {})  # carries the sign-in; sent to `base_url`'s origin only
        self.allow_private, self.sleep, self.limits = allow_private, sleep, limits
        self.challenge = challenge  # turns a `WWW-Authenticate` answer into a new `Authorization` value
        # one request, how often it is tried, and the longest wait between tries
        self.timeout, self.attempts, self.max_wait = timeout, attempts, max_wait
        self.session = session or requests.Session()
        self.session.trust_env = False

    def url(self, path: str) -> str:
        return urljoin(self.base_url, path.lstrip("/")) if self.base_url and "://" not in path else path

    def _send(self, method: str, url: str, headers: Mapping[str, str], **kwargs: Any) -> requests.Response:
        """One request, redirects followed by hand so that each hop is checked."""
        own = origin(self.base_url or url)
        for _ in range(REDIRECTS + 1):
            signed = dict(headers)
            if origin(url) == own:
                signed = {**self.headers, **signed}
            elif "Authorization" in signed:
                del signed["Authorization"]
            try:
                endpoint.check_endpoint(url, self.allow_private, origin(url) == own and bool(self.headers))
            except endpoint.SourceError as error:
                raise Unsupported(str(error)) from error
            if PACE is not None:
                PACE.take(1)
            answer = self.session.request(method, url, headers=signed, allow_redirects=False, timeout=self.timeout,
                                          **kwargs)
            target = answer.headers.get("Location")
            if answer.status_code not in (301, 302, 303, 307, 308) or not target:
                return answer
            answer.close()
            if method not in ("GET", "HEAD"):
                raise Unsupported(f"{urlsplit(url).hostname} redirects a {method}; give the address it names")
            url = urljoin(url, target)
            kwargs.pop("params", None)  # the new address has its own
        raise Unsupported(f"more than {REDIRECTS} redirects")

    def request(self, method: str, path: str, *, headers: Mapping[str, str] | None = None, stream: bool = False,
                **kwargs: Any) -> requests.Response:
        """A successful answer, or a typed error. Lost connections, 429 and 5xx are tried again."""
        url = self.url(path)
        host = urlsplit(url).hostname
        body = kwargs.get("data")
        for attempt in range(1, self.attempts + 1):
            wait: float | None = None
            if body is not None and hasattr(body, "seek"):
                body.seek(0)  # an upload that is tried again starts at its beginning
            try:
                answer = self._send(method, url, headers or {}, stream=stream, **kwargs)
            except (requests.ConnectionError, requests.Timeout) as error:
                if attempt == self.attempts:
                    raise PluginError(f"no answer from {host} ({type(error).__name__})",
                                      next_step="Check the network, then continue with `av migrate resume`.") from error
            else:
                code = answer.status_code
                if code < 300:
                    _note_retiring(host or "", answer.headers)
                    return answer
                answer.close()
                asked = answer.headers.get("WWW-Authenticate") if code == 401 and self.challenge else None
                if asked and attempt == 1 and self.challenge:
                    token = self.challenge(asked)
                    if token:
                        self.headers["Authorization"] = token
                        continue
                if code in (401, 403) and answer.headers.get("X-RateLimit-Remaining") != "0":
                    raise AuthError(f"{host} refused the sign-in ({code})")
                if code in (404, 410):
                    raise NotFound(f"{urlsplit(url).path} is not there ({code})")
                if code not in (403, 408, 429) and code < 500:
                    raise PluginError(f"{host} answered {code}")
                wait = retry_after(answer.headers)
                if attempt == self.attempts or (wait or 0) > self.max_wait:
                    raise RateLimited(f"{host} answered {code}" + (f"; try again in {wait:g} s" if wait else ""),
                                      retry_after=wait)
            Http.retried += 1
            self.sleep(wait if wait is not None else min(2.0 ** (attempt - 1), self.max_wait))
        raise AssertionError("unreachable")  # pragma: no cover - every last attempt raises above

    def bytes(self, path: str, limit: int, **kwargs: Any) -> bytes:
        with self.request("GET", path, stream=True, **kwargs) as answer:
            out = bytearray()
            for block in answer.iter_content(CHUNK):
                out += block
                if len(out) > limit:
                    raise Damaged(f"the answer is larger than {limit} bytes")
        return bytes(out)

    def json(self, path: str, **kwargs: Any) -> Any:
        return load_json(self.bytes(path, self.limits.json_bytes, **kwargs), self.limits)

    def pages(self, path: str, *, params: Mapping[str, Any] | None = None, most: int = 100_000) -> Iterator[Any]:
        """JSON pages that name the next one in the `Link` header. A repeated address ends with an error, not a loop."""
        url: str | None = self.url(path)
        seen: set[str] = set()
        query = dict(params or {}) or None
        while url:
            if url in seen or len(seen) >= most:
                raise Damaged("the source's pages never end")
            seen.add(url)
            answer = self.request("GET", url, stream=True, params=query)
            with answer:
                data = bytearray()
                for block in answer.iter_content(CHUNK):
                    data += block
                    if len(data) > self.limits.json_bytes:
                        raise Damaged("a page is too large")
                following = answer.links.get("next", {}).get("url")
            yield load_json(bytes(data), self.limits)
            url, query = (urljoin(url, following) if following else None), None
            if url and origin(url) != origin(self.base_url or url):
                raise Damaged("the next page is on another server")
