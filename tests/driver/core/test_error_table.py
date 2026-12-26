"""The one error table: what each reason means to a script, to a POSIX program and to a Windows program."""
import errno

import pytest

from av_driver import errors

TABLE = [  # reason, exit code, POSIX, Windows
    ("driver_required", 28, None, None), ("module_disabled", 28, None, None), ("switched_off", 28, None, None),
    ("mount_failed", 29, None, None), ("name_conflict", 29, None, None), ("mountpoint_invalid", 29, None, None),
    ("not_found", 15, "ENOENT", "STATUS_OBJECT_NAME_NOT_FOUND"), ("integrity_failed", 26, "EIO", "STATUS_FILE_CORRUPT_ERROR"),
    ("unavailable_offline", 15, "EIO", "STATUS_NETWORK_UNREACHABLE"), ("auth_failed", 12, "EACCES", "STATUS_ACCESS_DENIED"),
    ("access_denied", 22, "EACCES", "STATUS_ACCESS_DENIED"), ("read_only", 15, "EROFS", "STATUS_MEDIA_WRITE_PROTECTED"),
    ("disk_full", 15, "ENOSPC", "STATUS_DISK_FULL"), ("branch_moved", 14, None, None),
]


@pytest.mark.parametrize("reason, exit_code, posix, windows", TABLE)
def test_a_reason_means_the_same_everywhere(reason, exit_code, posix, windows):
    error = errors.DriverError(reason, "text")
    assert error.exit_code == exit_code
    assert errors.TABLE[reason][2:] == (posix, windows)
    assert posix is None or hasattr(errno, posix)
