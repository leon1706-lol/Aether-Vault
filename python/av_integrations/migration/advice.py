"""What a plan recommends: a mode and why, how sure each conversion is, the calls and traffic it needs and whether the
data travels encrypted. Confidence is one of three words, never a percentage."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from urllib.parse import quote, urlsplit

import requests

EXACT, LIKELY, UNCERTAIN = "exact", "likely", "uncertain"
_PLAIN = ("http", "git", "ftp", "ws")
_HERE = ("localhost", "127.0.0.1", "::1")
_HYBRID_FROM = 100 * 10 ** 9


def travels(address: str) -> bool | None:
    """True encrypted, False not, None when it does not leave this computer."""
    parts = urlsplit(address)
    if len(parts.scheme) < 2 or parts.scheme == "file" or (parts.hostname or "") in _HERE:  # a path or a drive letter
        return None
    return parts.scheme not in _PLAIN


def bucket_region(location: str, environment: Mapping[str, str], session: Any = None) -> str | None:
    """The region a bucket reports, in lower case: S3 in a header of any answer, Google in the bucket's record (with a
    token). None where it cannot be read: Azure, a server of your own, or no answer."""
    scheme, _, rest = location.partition("://")
    bucket = quote(rest.partition("/")[0], safe="")
    web = session or requests
    try:
        if scheme == "s3" and bucket and not (environment.get("AWS_ENDPOINT_URL_S3") or environment.get("AWS_ENDPOINT_URL")):
            found = web.head(f"https://s3.amazonaws.com/{bucket}", timeout=10, allow_redirects=False)
            return str(found.headers.get("x-amz-bucket-region", "")).lower() or None
        token = environment.get("GOOGLE_OAUTH_ACCESS_TOKEN")
        if scheme == "gs" and bucket and token:
            found = web.get(f"https://storage.googleapis.com/storage/v1/b/{bucket}", params={"fields": "location"},
                            headers={"Authorization": f"Bearer {token}"}, timeout=10, allow_redirects=False)
            return str(found.json().get("location", "")).lower() or None if found.status_code == 200 else None
    except (requests.RequestException, ValueError, AttributeError):
        return None
    return None


def data_path(location: str, connection_url: str = "") -> list[dict[str, Any]]:
    steps = [{"step": "source", "where": location, "encrypted": travels(location)}]
    if connection_url:
        steps.append({"step": "sign-in address", "where": connection_url, "encrypted": travels(connection_url)})
    steps.append({"step": "temporary and target", "where": "this computer", "encrypted": None})
    return steps


def recommend(revisions: int, size: int) -> dict[str, str]:
    if revisions <= 1:
        return {"mode": "snapshot", "why": "the source holds one state, so there is no history to keep"}
    if size > _HYBRID_FROM:
        return {"mode": "hybrid", "why": "the history is large; copying the newest of every branch and noting where the "
                                         "older files are needs much less space"}
    return {"mode": "history", "why": f"all {revisions} revisions are small enough to copy, so nothing is left behind"}


def confidence(mapping: tuple[Any, ...], verify: str) -> list[dict[str, str]]:
    files = ({"what": "file contents", "confidence": EXACT, "why": "every copied file is compared by hash"}
             if verify == "full" else
             {"what": "file contents", "confidence": LIKELY, "why": f"files are not all compared (--verify {verify})"})
    found = [files]
    for field in mapping:
        if field.kind == "not-mapped":
            continue
        level, why = {"mapped": (LIKELY, "a documented mapping"), "source-metadata": (EXACT, "kept as the source wrote it"),
                      "lossy": (UNCERTAIN, "loses detail")}[field.kind]
        found.append({"what": field.source, "confidence": level, "why": field.note or why})
    return found


def build(source: Any, plan: dict[str, Any], distinct: int) -> dict[str, Any]:
    remote = travels(plan["source"]["location"]) is not None
    mapping = tuple(getattr(source, "MAPPING", ()))
    needs = ["read access to the source; nothing is written there"]
    if plan["options"].get("connection"):
        needs.append("the sign-in of the named connection; a read-only one is enough")
    return {**recommend(plan["revisions"], plan["bytes"]),
            "needs": needs,
            "downtime": "none: the source stays usable while it is copied",
            "adapter": f"{plan['adapter']['name']}: {getattr(source, 'SUMMARY', 'a plugin')} "
                       f"(tested: {getattr(source, 'TESTED', 'by its author')})",
            "confidence": confidence(mapping, plan["options"]["verify"]),
            "not_taken": [field.source for field in mapping if field.kind == "not-mapped"],
            "requests": distinct + plan["revisions"] if remote else 0,
            "network_bytes": plan["bytes"] if remote else 0}
