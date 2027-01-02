"""What the registry client raises when the registry refuses, a branch moved or bytes are wrong."""
from __future__ import annotations


class AuthenticationError(Exception):
    """Raised when the server rejects a request with 401 — either no token was sent at all,
    or the one sent doesn't match the server's AV_API_TOKEN ("Protected" mode). Callers (CLI
    commands) catch this to prompt for the current token interactively rather than letting it
    look like a generic network/not-found failure."""


class PlanRequiredError(AuthenticationError):
    """The server refused a write because the plan ended or has no room. A subclass of AuthenticationError so every
    caller treats it alike: stop, keep the queue, say why."""

    av_code = "plan_required"


class InTrashError(AuthenticationError):
    """The project or branch was deleted and is still restorable; nothing is lost, the queue stays."""

    av_code = "validation"


class PolicyDeniedError(AuthenticationError):
    """A company rule on the registry refused the change."""

    av_code = "policy_denied"


class AccountLockedError(AuthenticationError):
    """The account's PIN lock is on, so nothing is sent."""

    av_code = "account_locked"


_PLAN_REASONS = {
    "trial_ended": "your trial has ended", "storage_full": "the storage of your plan is full",
    "no_plan": "this workspace has no cloud plan", "subscription_ended": "your subscription has ended",
    "license_ended": "your license has expired", "not_in_plan": "your plan does not include this",
}


class RefRaceError(Exception):
    """Raised when update_ref(expected_hash=...) loses a compare-and-swap race. `.current`/
    `.expected` carry both hashes so the caller can attribute the race instead of just
    reporting a generic push failure."""

    def __init__(self, ref_name: str, current: str | None, expected: str):
        self.ref_name = ref_name
        self.current = current
        self.expected = expected
        super().__init__(
            f"ref '{ref_name}' race: expected {expected[:7] if expected else expected}, "
            f"server has {current[:7] if current else '(none)'}"
        )


class ObjectIntegrityError(Exception):
    """Raised internally by download_object() when the downloaded bytes' SHA-256 doesn't
    match the hash they were fetched by -- never propagated to a caller (download_object
    catches it and returns False, same contract as any other download failure), just gives
    the log line a precise reason instead of a bare False."""
