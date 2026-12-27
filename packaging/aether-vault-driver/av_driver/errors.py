"""One error table: reason -> published exit code, POSIX errno name, Windows status. Exit codes, file errors and docs read it."""
from __future__ import annotations

from av_sdk.storage import StorageError

# reason: (error code, exit code, errno name, NTSTATUS name)
TABLE: dict[str, tuple[str, int, str | None, str | None]] = {
    "driver_required": ("driver_required", 28, None, None),
    "module_disabled": ("driver_required", 28, None, None),
    "switched_off": ("driver_required", 28, None, None),
    "safe_mode": ("driver_required", 28, None, None),
    "mount_failed": ("mount_failed", 29, None, None),
    "name_conflict": ("mount_failed", 29, None, None),
    "mountpoint_invalid": ("mount_failed", 29, None, None),
    "not_found": ("validation", 15, "ENOENT", "STATUS_OBJECT_NAME_NOT_FOUND"),
    "integrity_failed": ("integrity_failed", 26, "EIO", "STATUS_FILE_CORRUPT_ERROR"),
    "unavailable_offline": ("validation", 15, "EIO", "STATUS_NETWORK_UNREACHABLE"),
    "auth_failed": ("auth_failed", 12, "EACCES", "STATUS_ACCESS_DENIED"),
    "access_denied": ("tenant_denied", 22, "EACCES", "STATUS_ACCESS_DENIED"),
    "read_only": ("validation", 15, "EROFS", "STATUS_MEDIA_WRITE_PROTECTED"),
    "disk_full": ("validation", 15, "ENOSPC", "STATUS_DISK_FULL"),
    "quota_exceeded": ("validation", 15, "EDQUOT", "STATUS_QUOTA_EXCEEDED"),
    "branch_moved": ("merge_conflict", 14, None, None),
    "format_unsupported": ("format_unsupported", 25, None, None),
    "validation": ("validation", 15, None, None),
}


class DriverError(StorageError):
    """A Driver failure. `.reason` is a key of TABLE; `.code` and `.exit_code` follow from it."""

    def __init__(self, reason: str, message: str) -> None:
        code = TABLE[reason][0]
        super().__init__(code, message, reason)
        self.exit_code = TABLE[reason][1]  # type: ignore[misc]


def as_driver_error(error: StorageError) -> DriverError:
    """What a failed read of an object means to a program: missing bytes are "not reachable", never "no such file"."""
    if isinstance(error, DriverError):
        return error
    reason = {"hash_mismatch": "integrity_failed", "not_found": "unavailable_offline", "remote_error": "unavailable_offline"}.get(
        str(error.reason), str(error.reason))
    return DriverError(reason if reason in TABLE else "validation", str(error))


def errno_name(reason: str) -> str | None:
    return TABLE[reason][2]


def ntstatus_name(reason: str) -> str | None:
    return TABLE[reason][3]
