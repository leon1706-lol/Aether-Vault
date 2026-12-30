"""C2: the SDK's typed exceptions mirror the CLI exit-code registry exactly (codes 10-31)."""
import pytest

from av_sdk import exceptions as sdk
from python.av_cli import core


def test_the_sdk_table_equals_the_cli_table():
    assert sdk.EXIT_CODES == {code: getattr(core, f"EXIT_{name}") for code, name in {
        "not_a_repo": "NOT_A_REPO", "nothing_to_commit": "NOTHING_TO_COMMIT", "auth_failed": "AUTH_FAILED",
        "unreachable_queued": "UNREACHABLE_QUEUED", "merge_conflict": "CONFLICT", "validation": "VALIDATION",
        "policy_denied": "POLICY_DENIED", "budget_exhausted": "BUDGET_EXHAUSTED", "frozen": "FROZEN",
        "review_required": "REVIEW_REQUIRED", "scope_denied": "SCOPE_DENIED", "login_required": "LOGIN_REQUIRED",
        "tenant_denied": "TENANT_DENIED",
        "plan_required": "PLAN_REQUIRED", "account_locked": "ACCOUNT_LOCKED",
        "format_unsupported": "FORMAT_UNSUPPORTED", "integrity_failed": "INTEGRITY_FAILED",
        "edition_required": "EDITION_REQUIRED", "driver_required": "DRIVER_REQUIRED",
        "mount_failed": "MOUNT_FAILED", "migration_incomplete": "MIGRATION_INCOMPLETE",
        "plugin_refused": "PLUGIN_REFUSED"}.items()}
    assert sdk.EXIT_CODES == core._EXIT_CODES
    assert sorted(sdk.EXIT_CODES.values()) == list(range(10, 32))


@pytest.mark.parametrize("code,exit_code", sorted(sdk.EXIT_CODES.items(), key=lambda kv: kv[1]))
def test_every_code_has_its_own_typed_class_carrying_the_right_exit_code(code, exit_code):
    err = sdk.error_from_code(code, "boom")
    assert type(err) is not sdk.SDKError, f"{code} has no typed subclass"
    assert isinstance(err, sdk.SDKError) and err.code == code and err.exit_code == exit_code
    assert err.message == "boom" and f"[{code}]" in repr(err)


def test_an_unknown_code_falls_back_to_the_base_class_with_the_validation_exit():
    err = sdk.error_from_code("something_new", "x")
    assert type(err) is sdk.SDKError and err.exit_code == 15
