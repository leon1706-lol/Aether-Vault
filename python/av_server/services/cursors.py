"""Part of the registry server: cursors."""


import base64
from fastapi import HTTPException
from datetime import datetime, timezone


def _parse_iso_dt(value: str, field: str) -> datetime:
    """ISO-8601 audit filter parsing; invalid input is a 422, never a silent match-all."""
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (ValueError, TypeError):
        raise HTTPException(status_code=422, detail=f"Invalid {field} timestamp: {value!r}")
    # Naive UTC storage throughout the schema (see utcnow_naive) — normalize aware inputs.
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed


def _encode_id_cursor(row_id: int) -> str:

    return base64.urlsafe_b64encode(f"id:{row_id}".encode()).decode().rstrip("=")


def _decode_id_cursor(cursor: str) -> int:

    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        raw = base64.urlsafe_b64decode(padded.encode()).decode()
        if not raw.startswith("id:"):
            raise ValueError
        return int(raw[3:])
    except Exception:
        raise HTTPException(status_code=422, detail=f"Invalid cursor: {cursor!r}")
