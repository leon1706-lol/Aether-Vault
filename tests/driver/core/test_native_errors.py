"""The compiled core returns no error of its own besides "this mount is gone": every refusal with a reason comes from Python,
which maps it with `av_driver.errors.TABLE`. A new code here would need that table generated into C++."""
import re
from pathlib import Path

SOURCES = Path(__file__).resolve().parents[3] / "packaging" / "aether-vault-driver" / "native" / "src" / "core"
# the mount is gone (Dokany, FUSE), and ProjFS refusing a change or a file of a mount that is going away
ALLOWED = {"0xC000000D", "-ENOTCONN", "-107", "ERROR_ACCESS_DENIED", "ERROR_GEN_FAILURE", "ERROR_INSUFFICIENT_BUFFER"}
CODE = re.compile(r"0xC[0-9A-F]{7}|-E[A-Z]{3,}\b|return -\d+;|HRESULT_FROM_WIN32\((ERROR_\w+)\)")


def test_the_compiled_core_has_no_error_codes_of_its_own():
    found = set()
    for path in SOURCES.iterdir():
        for line in path.read_text(encoding="utf-8").splitlines():
            code = line.split("//")[0]
            for match in CODE.finditer(code):
                found.add(match.group(1) or match.group(0).removeprefix("return ").rstrip(";"))
    assert found and found <= ALLOWED, found - ALLOWED
