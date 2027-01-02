"""The routes of the vault area, in the order the server has always registered them."""
from fastapi import APIRouter

from . import commits, objects, repository

router = APIRouter()
for _part in (objects, commits, repository):
    router.include_router(_part.router)
