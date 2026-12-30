"""The kernel module's interface document says what `avfs_uapi.h` and the handlers say."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
MODULE = ROOT / "packaging" / "aether-vault-kmod" / "src"
HEADER = (MODULE / "avfs_uapi.h").read_text(encoding="utf-8")
SOURCE = (MODULE / "avfs_lite.c").read_text(encoding="utf-8")
RULES = (MODULE / "avfs_rules.h").read_text(encoding="utf-8")
DOC = (ROOT / "docs" / "driver" / "linux-kernel-module.md").read_text(encoding="utf-8").split("## Interface", 1)[1]


def test_the_version_and_every_ioctl_number_and_field_are_there():
    version = re.search(r"#define AVFS_ABI_VERSION (\d+)", HEADER).group(1)
    assert f"version **{version}**" in DOC
    for name, number in re.findall(r"#define (AVFS_IOC_\w+) _IO\w*\(0xA7, (\d+)", HEADER):
        assert re.search(rf"\| `{name}` \| {number} \|", DOC), name
    fields = re.findall(r"^\t__(\w+) (\w+);", HEADER.split("struct avfs_add {", 1)[1].split("};", 1)[0], re.M)
    documented = re.findall(r"^\| `(\w+)` \| `__(\w+)` \|", DOC, re.M)
    assert [(name, kind) for name, kind in documented] == [(name, kind) for kind, name in fields]
    flags = re.findall(r"#define (AVFS_ADD_\w+) (\d+)u", HEADER)
    assert all(f"`{name}` ({value})" in DOC for name, value in flags) and flags


def test_every_error_a_call_can_give_is_listed():
    handlers = SOURCE.split("static int avfs_insert", 1)[1].split("static const struct inode_operations", 1)[0]
    given = set(re.findall(r"-(E[A-Z]+)\b", handlers))
    listed = set(re.findall(r"`(E[A-Z]+)`", DOC))
    assert given - listed == set() and "ENOTTY" in listed


def test_the_path_limits_are_the_rules_header_s():
    longest = re.search(r"#define AVFS_PATH_MAX (\d+)u", RULES).group(1)
    name = re.search(r"#define AVFS_NAME_MAX (\d+)u", RULES).group(1)
    assert f"at most {longest}" in DOC and f"at most {name} bytes" in DOC


def test_the_mount_options_are_the_parsed_ones():
    options = re.findall(r'fsparam_\w+\("(\w+)"', SOURCE)
    assert options == ["uid", "shared"] and all(option in DOC for option in options)
