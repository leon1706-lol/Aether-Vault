"""What the adapters of web services share: the connection's sign-in and one client, made on first use.

Retries, `Retry-After`, paging and the pace of a run are `http.Http`'s; this only opens it the same way everywhere."""
from __future__ import annotations

from typing import Any

from av_plugin_sdk.context import Context
from av_plugin_sdk.errors import NotFound

from .http import Http


class Service:
    """Mixed in before `Source`. An adapter says in `_new_client` where its server is and how it signs in."""

    context: Context
    _http: Any = None

    def _secret(self) -> str:
        connection = self.context.connection
        return connection.secret if connection else ""

    def _option(self, name: str, default: str = "") -> str:
        connection = self.context.connection
        return connection.options.get(name, default) if connection else default

    def _server_url(self, default: str = "") -> str:
        connection = self.context.connection
        return (connection.url if connection else "") or default

    def _bearer(self, scheme: str = "Bearer") -> dict[str, str]:
        secret = self._secret()
        return {"Authorization": f"{scheme} {secret}"} if secret else {}

    def _need(self, present: object, message: str) -> None:
        """Refuse when the connection lacks what is needed; a client handed in by the context needs nothing."""
        if not present and self.context.http is None:
            raise NotFound(message)

    def _http_to(self, base: str, headers: dict[str, str] | None = None, **more: Any) -> Any:
        return self.context.http or Http(base, headers=headers,
                                         allow_private=self._option("allow_private") == "true", **more)

    def _new_client(self) -> Any:
        raise NotImplementedError

    def _client(self) -> Any:
        if self._http is None:
            self._http = self._new_client()
        return self._http
