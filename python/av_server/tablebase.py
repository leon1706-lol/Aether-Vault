"""What every table file uses: the declarative base, the clock, ids and the usual columns."""
from datetime import datetime, timezone
import uuid
from sqlalchemy import Column, DateTime, ForeignKey, String
from sqlalchemy.orm import declarative_base


Base = declarative_base()


def utcnow_naive() -> datetime:
    """Timezone-aware UTC 'now', returned as a naive datetime.

    Replaces the deprecated datetime.utcnow(). We strip tzinfo so the value stays
    compatible with the naive DateTime columns used throughout the schema (mixing naive
    and aware datetimes in comparisons raises TypeError).
    """
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _new_uuid() -> str:
    return str(uuid.uuid4())


DEFAULT_TENANT_ID = "00000000-0000-0000-0000-000000000001"


def _key() -> Column:
    return Column(String, primary_key=True, default=_new_uuid)


def _created() -> Column:
    return Column(DateTime, nullable=False, default=utcnow_naive)


def _tenant() -> Column:
    return Column(String, ForeignKey("tenants.id"), nullable=False, index=True)
