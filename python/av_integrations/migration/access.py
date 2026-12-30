"""Who had which access where a project comes from, asked of the hosting service, so that the registry can suggest
roles that an admin then applies. Nothing is granted here, and a service that cannot be asked gives an empty list."""
from __future__ import annotations

from typing import Any
from urllib.parse import quote, urlsplit

import requests

from av_plugin_sdk.context import Connection
from av_plugin_sdk.errors import PluginError

from ..core.http import Http

HOSTS = {"github.com": "github", "gitlab.com": "gitlab", "huggingface.co": "huggingface"}
#: GitLab's numbers, by the names its own documentation gives them
GITLAB_LEVELS = {10: "guest", 15: "planner", 20: "reporter", 25: "security", 30: "developer", 40: "maintainer",
                 50: "owner"}
MOST = 5000


def _place(location: str, adapter: str) -> tuple[str, str]:
    """`(host, path)` of a repository address; `("", "")` when it names no server."""
    if "://" in location:
        parts = urlsplit(location)
        host, path = parts.hostname or "", parts.path
    elif "@" in location and ":" in location.split("@", 1)[1]:  # git@host:owner/name
        host, path = location.split("@", 1)[1].split(":", 1)
    elif adapter == "huggingface":
        host, path = "huggingface.co", location
    else:
        return "", ""
    return host.lower(), path.strip("/").removesuffix(".git")


def listed(location: str, adapter: str, connection: Connection | None, *,
           session: requests.Session | None = None) -> tuple[str, list[dict[str, str]], str]:
    """`(platform, [{user, level}], note)`. The note says why nothing could be listed."""
    host, path = _place(location, adapter)
    platform = HOSTS.get(host, "")
    own = connection is not None and urlsplit(connection.url).hostname == host
    if not platform and connection is not None and connection.kind in ("github", "gitlab") and own:
        platform = connection.kind  # a server of your own, named by the connection
    if not platform or not path:
        return adapter, [], ""
    secret = connection.secret if connection else ""
    if not secret and platform != "huggingface":
        return platform, [], f"{platform} lists members only to a signed-in caller; give the job a connection"
    bearer = {"Authorization": f"Bearer {secret}"} if secret else {}
    try:
        if platform == "gitlab":
            base = f"https://{host}/api/v4"
            client = Http(base, headers={"PRIVATE-TOKEN": secret}, session=session)
            found = _paged(client, f"projects/{quote(path, safe='')}/members/all", "username",
                           lambda row: GITLAB_LEVELS.get(row.get("access_level"), str(row.get("access_level"))))
        elif platform == "github":
            api = "https://api.github.com" if host == "github.com" else f"https://{host}/api/v3"
            client = Http(api, headers={**bearer, "Accept": "application/vnd.github+json"}, session=session)
            found = _paged(client, f"repos/{path}/collaborators", "login", lambda row: str(row.get("role_name", "")))
        else:
            parts = [p for p in path.split("/") if p not in ("datasets", "spaces")]
            client = Http(f"https://{host}", headers=bearer, session=session)
            # the organisation's member list states no documented role: the registry then marks it unclear
            found = _paged(client, f"api/organizations/{quote(parts[0], safe='')}/members", "username",
                           lambda row: str(row.get("role", "")))
    except PluginError as error:
        return platform, [], f"the members could not be listed: {error.message}"
    return platform, found, ""


def _paged(client: Http, path: str, name: str, level: Any) -> list[dict[str, str]]:
    found: list[dict[str, str]] = []
    for page in client.pages(path, params={"per_page": 100}):
        for row in page if isinstance(page, list) else []:
            if isinstance(row, dict) and isinstance(row.get(name), str):
                found.append({"user": row[name], "level": level(row)})
        if len(found) >= MOST:
            break
    return found[:MOST]
