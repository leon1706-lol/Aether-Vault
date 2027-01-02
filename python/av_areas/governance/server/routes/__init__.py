"""The routes of the governance area."""
from fastapi import APIRouter

from . import audit, compliance, holds, trash

router = APIRouter()
for _part in (audit, holds, trash, compliance):
    router.include_router(_part.router)
