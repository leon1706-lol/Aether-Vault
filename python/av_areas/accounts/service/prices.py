"""Every price: before the cloud sells, `plans.json` in the source checkout; afterwards the server's price book.

The command gives two hooks: `context.extra["checkout"]()` finds the source checkout (or None) and
`context.extra["refresh_docs"](root)` rewrites the price tables and returns the changed files."""
from __future__ import annotations

import json
import re
from pathlib import Path

from av_core import price_rules, pricing
from av_core.errors import AVError
from av_engine import account_api, fsutil

from .. import contracts

CATALOG = Path("python") / "av_core" / "plans.json"


def _cloud_is_live(root: Path) -> bool:
    try:
        return bool(json.loads((root / "website" / "site.config.json").read_text(encoding="utf-8"))["cloud_live"])
    except (OSError, ValueError, KeyError):
        return False


def source(context, server: bool) -> Path | None:
    """The checkout whose plans.json is edited, or None for the server's price book."""
    if server:
        return None
    root = context.extra.get("checkout", lambda: None)()
    return root if root is not None and (root / CATALOG).exists() and not _cloud_is_live(root) else None


def server_call(command: str, method: str, path: str, body: dict | None = None):
    _, entry, token = account_api.account_token(None, command)
    return account_api.call(entry["url"], method, path, token=token, json_body=body, command=command)


def _block(text: str, name: str, start: int) -> tuple[int, int]:
    """The span of the object that follows `"name":` after `start`."""
    opening = text.index("{", text.index(f'"{name}":', start))
    depth = 0
    for position in range(opening, len(text)):
        depth += {"{": 1, "}": -1}.get(text[position], 0)
        if depth == 0:
            return opening, position + 1
    raise price_rules.PriceError(f"plans.json: '{name}' is not closed")


def edit_catalog_text(text: str, changes: list[dict]) -> str:
    """plans.json with the new numbers, everything else left as it is."""
    for change in changes:
        kind, name = price_rules.split_target(change["key"])
        section, _ = _block(text, price_rules.SECTIONS[kind][0], 0)
        start, end = _block(text, name, section)
        entry = text[start:end]
        for field, value in change["new"].items():
            entry, count = re.subn(rf'("{field}"\s*:\s*)(-?\d+|null)', lambda m, v=value: m[1] + json.dumps(v), entry,
                                   count=1)
            if count != 1:
                raise price_rules.PriceError(f"plans.json: no '{field}' in '{name}'")
        text = text[:start] + entry + text[end:]
    return text


def _history_path() -> Path:
    return fsutil.USER_CONFIG_DIR / "owner" / "price_history.json"


def _history() -> list[dict]:
    try:
        return json.loads(_history_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def _write_source(context, root: Path, changes: list[dict]) -> list[str]:
    path = root / CATALOG
    path.write_bytes(edit_catalog_text(path.read_text(encoding="utf-8"), changes).encode("utf-8"))
    return context.extra["refresh_docs"](root)


def listing(request: contracts.PriceList, context) -> dict:
    root = source(context, request.server)
    catalog = server_call("owner price list", "GET", "/api/platform/prices") if root is None \
        else pricing.shipped_catalog(root / CATALOG)
    data = {key: catalog[key] for key in ("currency", "plans", "discounts", "services")}
    if root is None:
        data["not_accepted"] = catalog["not_accepted"]
    return data


def _local_changes(catalog: dict, request: dict) -> list[dict]:
    if "set" in request:
        return price_rules.set_values(catalog, request["set"], request["values"])
    return price_rules.adjust(catalog, request["adjust"], request["by"], request["exact"])


def preview(request: contracts.PriceChange, context) -> dict:
    """What the change would do; nothing is written."""
    root = source(context, request.server)
    if root is None:
        return server_call("owner price preview", "POST", "/api/platform/prices/preview", request.request)
    catalog = pricing.shipped_catalog(root / CATALOG)
    try:
        changes = _local_changes(catalog, request.request)
    except price_rules.PriceError as exc:
        raise AVError("validation", str(exc)) from None
    return {"changes": changes, "currency": catalog["currency"],
            "warnings": price_rules.below_cost(price_rules.apply_to(catalog, changes))}


def apply(request: contracts.PriceChange, context) -> dict:
    """Writes the change. The checkout's answer names the file; the server's says when customers pay it."""
    root = source(context, request.server)
    if root is None:
        return server_call("owner price apply", "POST", "/api/platform/prices", request.request)
    changes = preview(request, context)["changes"]
    refreshed = _write_source(context, root, changes)
    fsutil.atomic_write_json(_history_path(), _history() + [changes])
    return {"file": CATALOG.as_posix(), "docs_refreshed": len(refreshed)}


def history(request: contracts.PriceList, context) -> dict:
    if source(context, request.server) is None:
        return {"changes": server_call("owner price history", "GET", "/api/platform/prices/history")}
    return {"changes": [change for batch in reversed(_history()) for change in batch]}


def undo(request: contracts.PriceList, context) -> dict:
    root = source(context, request.server)
    if root is None:
        return {"changes": server_call("owner price undo", "POST", "/api/platform/prices/undo", {})["changes"]}
    entries = _history()
    if not entries:
        raise AVError("validation", "No price change to take back.")
    changes = [{"key": c["key"], "old": c["new"], "new": c["old"]} for c in entries[-1]]
    _write_source(context, root, changes)
    fsutil.atomic_write_json(_history_path(), entries[:-1])
    return {"changes": changes}
