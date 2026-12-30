"""Secrets and personal data in what a migration brings in. A finding names the file, the line and the kind, never the
value. It is a help: it cannot find everything."""
from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import BinaryIO

#: what may be done when a secret is found; `stop` waits for a person or a rule
ACTIONS = ("stop", "exclude", "redact", "import")
REMOVED = b"[removed by AV]"
PIECE = 1 << 20

#: kind -> pattern; the group named `v` is the secret itself
_SECRETS = {name: re.compile(pattern) for name, pattern in {
    "aws access key": rb"\b(?P<v>(?:AKIA|ASIA)[0-9A-Z]{16})\b",
    "github token": rb"\b(?P<v>gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{60,})",
    "hugging face token": rb"\b(?P<v>hf_[A-Za-z0-9]{30,})",
    "slack token": rb"\b(?P<v>xox[abprs]-[A-Za-z0-9-]{10,})",
    "google api key": rb"\b(?P<v>AIza[0-9A-Za-z_-]{35})",
    "api key": rb"\b(?P<v>sk-[A-Za-z0-9_-]{32,}|sk_live_[A-Za-z0-9]{16,})",
    "web token": rb"\b(?P<v>eyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,})",
    "password in an address": rb"[a-z][a-z0-9+.-]{1,20}://[^/\s:@\"']{1,64}:(?P<v>[^/\s:@\"'$<{]{3,128})@",
    "password or token setting": rb"(?i)(?:password|passwd|secret|token|api[_-]?key|access[_-]?key)[\"']?\s*[:=]\s*"
                                 rb"[\"'](?P<v>[^\"'\s$<{]{8,200})[\"']",
}.items()}
_KEY_BEGIN = re.compile(rb"-----BEGIN [A-Z0-9 ]{0,30}PRIVATE KEY(?: BLOCK)?-----")
_KEY_END = re.compile(rb"-----END [A-Z0-9 ]{0,30}PRIVATE KEY(?: BLOCK)?-----")
#: values that stand for a secret without being one
_PLACEHOLDER = re.compile(rb"(?i)^(?:x+|\*+|\.+|change.?me.*|example.*|your[_-].*|dummy.*|redacted|password\d*)$")
_EMAIL = re.compile(rb"\b[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,190}\.[A-Za-z]{2,24}\b")
_PHONE = re.compile(rb"(?<![\w+])\+[1-9]\d{0,2}(?:[ ()/-]{0,2}\d){7,12}(?!\d)")
_IBAN = re.compile(rb"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,3})?\b")
_TELLING = frozenset("name firstname lastname surname fullname email mail phone mobile address birthdate birthday dob "
                     "iban ssn passport salary diagnosis".split())


@dataclass(frozen=True, order=True)
class Finding:
    path: str
    line: int
    kind: str
    secret: bool = True


def is_text(head: bytes) -> bool:
    return b"\0" not in head


def _iban(match: bytes) -> bool:
    compact = match.replace(b" ", b"").decode("ascii")
    digits = "".join(str(int(c, 36)) for c in compact[4:] + compact[:4])
    return 15 <= len(compact) <= 34 and int(digits) % 97 == 1


def _spans(piece: bytes) -> list[tuple[int, int, str]]:
    found = []
    for kind, pattern in _SECRETS.items():
        for match in pattern.finditer(piece):
            if not _PLACEHOLDER.match(match["v"]):
                found.append((*match.span("v"), kind))
    return sorted(found)


def _personal(piece: bytes) -> list[str]:
    found = ["e-mail address"] * len(_EMAIL.findall(piece)) + ["phone number"] * len(_PHONE.findall(piece))
    return found + ["bank account number"] * sum(_iban(m) for m in _IBAN.findall(piece))


def _pieces(handle: BinaryIO) -> Iterator[tuple[int, bytes]]:
    """(line number, bytes) in order; a line too long for memory is cut between two words."""
    number, rest = 1, b""
    while True:
        read = handle.readline(PIECE)
        piece = rest + read
        if not piece:
            return
        rest = b""
        if read and not piece.endswith(b"\n") and len(read) == PIECE:
            cut = max(piece.rfind(mark) for mark in (b" ", b",", b"\"", b"'", b";"))
            if cut > 0:
                piece, rest = piece[:cut + 1], piece[cut + 1:]
        yield number, piece
        number += piece.count(b"\n")


def _blank(part: bytes) -> tuple[bytes, list[str]]:
    clean, at, kinds = [], 0, []
    for start, stop, kind in _spans(part):
        if start < at:
            continue  # the same text matched two patterns
        clean += [part[at:start], REMOVED]
        at = stop
        kinds.append(kind)
    return b"".join(clean) + part[at:], kinds


def _walk(handle: BinaryIO) -> Iterator[tuple[int, bytes, list[str], bytes]]:
    """(line, piece, secret kinds, the piece with secrets blanked) for every piece; a private key runs over lines,
    and what stands before or after one on the same line is read like any other text."""
    inside = False
    for number, piece in _pieces(handle):
        line_end = len(piece.rstrip(b"\r\n"))
        out: list[bytes] = []
        kinds: list[str] = []
        at = 0
        while True:
            if inside:
                end = _KEY_END.search(piece, at)
                if end is None:
                    out.append(piece[max(at, line_end):])
                    break
                inside, at = False, end.end()
            begin = _KEY_BEGIN.search(piece, at)
            clean, found = _blank(piece[at:begin.start() if begin else len(piece)])
            out.append(clean)
            kinds += found
            if begin is None:
                break
            out.append(REMOVED)
            kinds.append("private key")
            inside, at = True, begin.end()
        yield number, piece, kinds, b"".join(out)


def scan(path: str, handle: BinaryIO, *, personal: bool = True) -> list[Finding]:
    """Every finding in a text file; a binary file is not read."""
    head = handle.read(8192)
    if not is_text(head):
        return []
    handle.seek(0)
    found = []
    for number, piece, kinds, _clean in _walk(handle):
        found += [Finding(path, number, kind) for kind in kinds]
        if personal:
            found += [Finding(path, number, kind, secret=False) for kind in _personal(piece)]
            if number == 1 and path.lower().endswith((".csv", ".tsv")):
                columns = re.split(r"[,;\t]", piece.decode("utf-8", "replace").strip().lower())
                found += [Finding(path, 1, f"column '{name}'", secret=False)
                          for name in (c.strip(" \"'").replace("_", "") for c in columns) if name in _TELLING]
    return found


def redact(source: BinaryIO, target: BinaryIO) -> int:
    """Writes `source` with its secrets blanked; returns how many."""
    count = 0
    for _number, _piece, kinds, clean in _walk(source):
        count += len(kinds)
        target.write(clean)
    return count


def waits(findings: list[Finding], action: str) -> bool:
    """Whether the run must pause: a secret was found and nothing says what to do with it."""
    if action not in ACTIONS:
        raise ValueError(f"on_secret is one of {', '.join(ACTIONS)}")
    return action == "stop" and any(f.secret for f in findings)
