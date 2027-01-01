"""Error codes and exit codes, one table for the command line, the SDK and every area.

The table is part of the agent contract (`docs/agents/for-agents.md`) and modelled in `formal/AetherVaultFormal/ExitCodes.lean`.
A new code is added here, in the Lean file and in the regenerated cases together.
"""
from __future__ import annotations

EXIT_OK = 0
EXIT_USAGE = 2                    # click's own usage-error code
EXIT_NOT_A_REPO = 10
EXIT_NOTHING_TO_COMMIT = 11
EXIT_AUTH_FAILED = 12
EXIT_UNREACHABLE_QUEUED = 13      # work is SAFE (queued), registry unreachable
EXIT_CONFLICT = 14                # merge conflicts present, nothing touched
EXIT_VALIDATION = 15              # bad input values
EXIT_POLICY_DENIED = 16           # promotion/branch policy rejected the action
EXIT_BUDGET_EXHAUSTED = 17        # a budget dimension is now exceeded (the spend still recorded)
EXIT_FROZEN = 18                  # project is frozen; promotions/self-edits are paused
EXIT_REVIEW_REQUIRED = 19         # improver promotion needs reviewer approval / has open critiques
EXIT_SCOPE_DENIED = 20            # token authenticated but lacks the required scope (server 403)
# 21, not 12 (auth_failed): an unapproved or expired device code is not a rejected credential, and agents retry differently.
EXIT_LOGIN_REQUIRED = 21          # av login's device-code flow timed out with no approval
EXIT_TENANT_DENIED = 22
EXIT_PLAN_REQUIRED = 23           # the plan ended or has no room; queued work is kept
EXIT_ACCOUNT_LOCKED = 24          # the account's PIN lock is on; local work still saves
EXIT_FORMAT_UNSUPPORTED = 25      # the repository needs a newer av; reading still works
EXIT_INTEGRITY_FAILED = 26        # stored or received data does not match its hash
EXIT_EDITION_REQUIRED = 27        # the command needs AV Main
EXIT_DRIVER_REQUIRED = 28         # AV Driver, one of its modules or the filesystem driver is missing or off
EXIT_MOUNT_FAILED = 29            # a mount could not be made or kept
EXIT_MIGRATION_INCOMPLETE = 30    # a migration paused or left items failed; it can be resumed
EXIT_PLUGIN_REFUSED = 31          # a plugin was refused: signature, trust, permission or compatibility

EXIT_CODES: dict[str, int] = {
    "not_a_repo": EXIT_NOT_A_REPO,
    "nothing_to_commit": EXIT_NOTHING_TO_COMMIT,
    "auth_failed": EXIT_AUTH_FAILED,
    "unreachable_queued": EXIT_UNREACHABLE_QUEUED,
    "merge_conflict": EXIT_CONFLICT,
    "validation": EXIT_VALIDATION,
    "policy_denied": EXIT_POLICY_DENIED,
    "budget_exhausted": EXIT_BUDGET_EXHAUSTED,
    "frozen": EXIT_FROZEN,
    "review_required": EXIT_REVIEW_REQUIRED,
    "scope_denied": EXIT_SCOPE_DENIED,
    "login_required": EXIT_LOGIN_REQUIRED,
    "tenant_denied": EXIT_TENANT_DENIED,
    "plan_required": EXIT_PLAN_REQUIRED,
    "account_locked": EXIT_ACCOUNT_LOCKED,
    "format_unsupported": EXIT_FORMAT_UNSUPPORTED,
    "integrity_failed": EXIT_INTEGRITY_FAILED,
    "edition_required": EXIT_EDITION_REQUIRED,
    "driver_required": EXIT_DRIVER_REQUIRED,
    "mount_failed": EXIT_MOUNT_FAILED,
    "migration_incomplete": EXIT_MIGRATION_INCOMPLETE,
    "plugin_refused": EXIT_PLUGIN_REFUSED,
}


def exit_code(code: str) -> int:
    """An unknown code is a validation failure."""
    return EXIT_CODES.get(code, EXIT_VALIDATION)


class AVError(Exception):
    """A failure with a code from the table. Each frame turns it into its own form: an exit code, an SDK error, an HTTP status."""

    def __init__(self, code: str, message: str, data: dict | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data or {}

    @property
    def exit_code(self) -> int:
        return exit_code(self.code)
