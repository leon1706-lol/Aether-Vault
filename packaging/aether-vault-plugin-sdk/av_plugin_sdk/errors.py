"""Typed failures of an adapter. Each carries the next step for the user."""
from __future__ import annotations


class PluginError(Exception):
    code = "failed"
    next_step = "Read the message above and run the command again."

    def __init__(self, message: str, *, next_step: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        if next_step:
            self.next_step = next_step

    def to_json(self) -> dict[str, str]:
        return {"code": self.code, "message": self.message, "next_step": self.next_step}


class AuthError(PluginError):
    code = "auth"
    next_step = "Check the connection with `av connection test NAME`."


class NotFound(PluginError):
    code = "not_found"
    next_step = "Check the address or name of the source."


class RateLimited(PluginError):
    code = "rate_limited"
    next_step = "Wait, then continue with `av migrate resume`."

    def __init__(self, message: str, *, retry_after: float | None = None, next_step: str | None = None) -> None:
        super().__init__(message, next_step=next_step)
        self.retry_after = retry_after


class Unsupported(PluginError):
    code = "unsupported"
    next_step = "Leave this item out, or ask the plugin's publisher to support it."


class Damaged(PluginError):
    code = "damaged"
    next_step = "Repair or re-copy the source data, then run `av migrate resume`."


class Cancelled(PluginError):
    code = "cancelled"
    next_step = "Continue with `av migrate resume`."


BY_CODE: dict[str, type[PluginError]] = {
    cls.code: cls for cls in (PluginError, AuthError, NotFound, RateLimited, Unsupported, Damaged, Cancelled)
}


def from_json(data: dict[str, str]) -> PluginError:
    cls = BY_CODE.get(data.get("code", ""), PluginError)
    return cls(data.get("message", "the plugin failed"), next_step=data.get("next_step"))
