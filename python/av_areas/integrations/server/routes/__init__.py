"""The integrations routes of the registry: webhooks and organisation migration."""
from fastapi import APIRouter

from . import migration, migration_admin, webhooks

router = APIRouter()
for part in (webhooks, migration, migration_admin):
    router.include_router(part.router)
