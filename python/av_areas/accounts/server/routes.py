"""The routes of the accounts area, in the order the server has always registered them."""
from fastapi import APIRouter

from . import accounts, launch_check, licenses, platform_admin, price_book, scim, sso_providers, support, tenants, trials, users
from .billing import programs as billing_programs
from .billing import routes as billing_routes

router = APIRouter()
for _part in (tenants, users, sso_providers, accounts, trials, billing_routes, billing_programs, licenses,
              platform_admin, support, price_book, launch_check, scim):
    router.include_router(_part.router)
