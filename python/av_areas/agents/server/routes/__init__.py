"""The routes of the agents area."""
from fastapi import APIRouter

from . import control, improvers, knowledge

router = APIRouter()
for _part in (improvers, control, knowledge):
    router.include_router(_part.router)
