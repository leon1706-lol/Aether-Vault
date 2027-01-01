"""The 14-day Team trial: one per verified account and computer, no payment data."""
from __future__ import annotations

from av_engine import account_api
from av_engine.device import device_hashes

from .. import contracts


def start(request: contracts.ForAccount, context) -> dict:
    _, entry, token = account_api.account_token(request.account, "trial start")
    return account_api.call(entry["url"], "POST", "/api/account/trial", token=token, json_body=device_hashes(),
                            command="trial start")


def status(request: contracts.ForAccount, context) -> dict:
    _, entry, token = account_api.account_token(request.account, "trial status")
    return account_api.call(entry["url"], "GET", "/api/account/trial", token=token, command="trial status")
