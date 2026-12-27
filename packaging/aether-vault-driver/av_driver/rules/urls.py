"""`av://` addresses: `av://[REMOTE/]PROJECT@REF/PATH[#tensor=NAME]` or `av://@sha256:<digest>[#tensor=NAME]`.

Only one spelling is accepted: the six reserved characters are written as `%XX` with capital hex digits, nothing else is
encoded. So what is printed parses back, and two different texts never mean the same thing."""
from __future__ import annotations

from dataclasses import dataclass

SCHEME, DIGEST, TENSOR = "av://", "@sha256:", "tensor="
RESERVED = "%@#/?:"
_CODES = {character: f"%{ord(character):02X}" for character in RESERVED}
_UNCODES = {code[1:]: character for character, code in _CODES.items()}


@dataclass(frozen=True)
class Address:
    digest: str = ""  # set for an object address; then there is no project
    remote: str = ""
    project: str = ""
    ref: str = ""
    path: tuple[str, ...] = ()
    tensor: str = ""


def _control(character: str) -> bool:
    return ord(character) < 32 or ord(character) == 127


def encode(text: str) -> str:
    return "".join(_CODES.get(character, character) for character in text)


def decode(text: str) -> str | None:
    """The text that `encode` turns into this one, or None when there is none."""
    out, at = [], 0
    while at < len(text):
        character = text[at]
        if character == "%":
            found = _UNCODES.get(text[at + 1:at + 3])
            if found is None:
                return None
            out.append(found)
            at += 3
        elif character in _CODES or _control(character):
            return None
        else:
            out.append(character)
            at += 1
    return "".join(out)


def name(text: str) -> bool:
    return text not in ("", ".", "..") and "\\" not in text and not any(_control(character) for character in text)


def segment(text: str) -> bool:
    return name(text) and "/" not in text


def digest(text: str) -> bool:
    return len(text) == 64 and all(character in "0123456789abcdef" for character in text)


def valid(address: Address) -> bool:
    if address.tensor and any(_control(character) for character in address.tensor):
        return False
    if address.digest:
        return digest(address.digest) and not (address.remote or address.project or address.ref or address.path)
    return (name(address.project) and (not address.remote or name(address.remote)) and name(address.ref)
            and all(segment(part) for part in address.path))


def render(address: Address) -> str:
    if address.digest:
        body = DIGEST + address.digest
    else:
        who = [address.remote, address.project] if address.remote else [address.project]
        body = "/".join(map(encode, who)) + "@" + "/".join(map(encode, (address.ref, *address.path)))
    fragment = "#" + TENSOR + encode(address.tensor) if address.tensor else ""
    return SCHEME + body + fragment


def parse(text: str) -> Address | None:
    if not text.startswith(SCHEME):
        return None
    body, has_fragment, fragment = text[len(SCHEME):].partition("#")
    tensor = ""
    if has_fragment:
        decoded = decode(fragment[len(TENSOR):]) if fragment.startswith(TENSOR) else None
        if not decoded:
            return None
        tensor = decoded
    if body.startswith(DIGEST):
        rest = body[len(DIGEST):]
        return Address(digest=rest, tensor=tensor) if digest(rest) else None
    authority, has_ref, tail = body.partition("@")
    who = [decode(part) for part in authority.split("/")]
    where = [decode(part) for part in tail.split("/")]
    if not has_ref or len(who) > 2 or any(part is None for part in who + where):
        return None
    address = Address(remote=(who[0] or "") if len(who) == 2 else "", project=who[-1] or "", ref=where[0] or "",
                      path=tuple(part or "" for part in where[1:]), tensor=tensor)
    if len(who) == 2 and not address.remote:
        return None
    return address if valid(address) else None


def pinned(address: Address) -> bool:
    """A commit or an object: nothing that can move to other bytes."""
    return bool(address.digest) or digest(address.ref)


def answer(readable: bool, present: bool) -> str:
    """A digest is not a key: an object the caller may not read is answered like one that does not exist."""
    return "found" if readable and present else "not_found"
