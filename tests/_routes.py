"""Every route of an app, those of included routers too: newer FastAPI keeps each router as one wrapper in `app.routes`."""
from __future__ import annotations


def all_routes(routes):
    for route in routes:
        inner = getattr(route, "original_router", None)
        if inner is not None:
            yield from all_routes(inner.routes)
        else:
            yield route
