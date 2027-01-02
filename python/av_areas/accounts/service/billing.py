"""The workspace's subscription. Payment itself happens on the provider's page."""
from __future__ import annotations

from av_core.errors import AVError
from av_engine import account_api

from .. import contracts, rules


def _call(command: str, account: str | None, method: str, route: str, body: dict | None = None) -> dict:
    _, entry, token = account_api.account_token(account, command)
    return account_api.call(entry["url"], method, f"/api/billing/{route}", token=token, json_body=body, command=command)


def status(request: contracts.ForAccount, context) -> dict:
    return _call("billing status", request.account, "GET", "status")


def upgrade(request: contracts.Upgrade, context) -> dict:
    """An existing subscription moves to the plan; else the answer is the payment page (`url`)."""
    current = _call("billing upgrade", request.account, "GET", "status")
    if current["subscription"]:
        return _call("billing upgrade", request.account, "POST", "plan", {"plan": request.plan, "users": request.users})
    if bool(request.company) == request.private or not request.country:
        raise AVError("validation", "Say who is buying: --company NAME or --private, and --country XX.")
    body = {"plan": request.plan, "users": request.users, "country": request.country,
            "buyer": "private" if request.private else "company"}
    if request.company:
        body["company"] = {"name": request.company, "vat_id": request.vat_id}
    else:
        body["withdrawal_consent"] = request.accept_withdrawal
    if request.referral:
        body["referral"] = request.referral
    return _call("billing upgrade", request.account, "POST", "checkout", body)


def users(request: contracts.SetSeats, context) -> dict:
    body = {"users": request.users, "confirm_cost": request.confirm_cost}
    if request.max_users is not None:
        body["max_users"] = request.max_users
    return _call("billing users", request.account, "POST", "users", body)


def portal(request: contracts.ForAccount, context) -> dict:
    return _call("billing portal", request.account, "POST", "portal", {})


def cancel(request: contracts.ForAccount, context) -> dict:
    return _call("billing cancel", request.account, "POST", "cancel", {})


def storage_limit(request: contracts.StorageLimit, context) -> dict:
    try:
        cents = rules.euro_cents(request.amount)
    except ValueError:
        raise AVError("validation", "AMOUNT is a sum in euros, such as 20 or 7.50, or `off`.") from None
    return _call("billing storage-limit", request.account, "POST", "storage-limit", {"cents": cents})


def referral(request: contracts.ForAccount, context) -> dict:
    return _call("billing referral", request.account, "GET", "referral")


def program(request: contracts.Program, context) -> dict:
    return _call("billing program", request.account, "POST", "programs", {"program": request.name, "note": request.note})


def paid_service(request: contracts.Program, context) -> dict:
    return _call("billing service", request.account, "POST", "services", {"service": request.name, "note": request.note})
