"""Checks a Migration Integrity Certificate without Aether-Vault: `python -m av_plugin_sdk.certificate FILE`.

Needs `cryptography` for the signature (`pip install "aether-vault-plugin-sdk[certificate]"`)."""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

VERSION = 1
COMPLETE, EXCEPTIONS = "complete", "complete_with_exceptions"
#: how the three separate answers are counted
ANSWERS = ("transfer", "verification", "meaning")


def signed_bytes(body: dict[str, Any]) -> bytes:
    """What the signature covers: the body as JSON with sorted keys."""
    return json.dumps(body, sort_keys=True).encode("utf-8")


def commitment(salt: str, value: str) -> str:
    return hashlib.sha256(f"{salt}\0{value}".encode()).hexdigest()


def fingerprint(public_key: bytes) -> str:
    digest = hashlib.sha256(public_key).hexdigest()[:16]
    return ":".join(digest[i:i + 4] for i in range(0, 16, 4))


def result_of(answers: list[tuple[int, int]], open_points: int, exceptions: int) -> str:
    """`complete` only when each answer covers every item and nothing is open or excepted."""
    if open_points or exceptions or any(done != total for done, total in answers):
        return EXCEPTIONS
    return COMPLETE


def _signature_problem(body: dict[str, Any], signature: dict[str, Any]) -> str | None:
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    except ImportError:
        return "cannot check the signature: install the `certificate` extra"
    try:
        if signature["algo"] != "ed25519":
            return f"unknown signature algorithm: {signature['algo']}"
        public = bytes.fromhex(signature["public_key"])
        Ed25519PublicKey.from_public_bytes(public).verify(base64.b64decode(signature["sig"], validate=True),
                                                          signed_bytes(body))
    except InvalidSignature:
        return "the certificate was changed after it was signed"
    except (KeyError, TypeError, ValueError):
        return "the signature is damaged"
    if body.get("signer", {}).get("fingerprint") != fingerprint(public):
        return "signed with another key than the certificate names"
    return None


def check(document: Any, *, key: str | None = None) -> list[str]:
    """What is wrong with a certificate; an empty list means it is unchanged and signed by the key it names."""
    if not isinstance(document, dict) or document.get("certificate_version") != VERSION:
        return [f"not a certificate of version {VERSION}"]
    body, signature = document.get("body"), document.get("signature")
    names = document.get("names", {})
    if not isinstance(body, dict) or not isinstance(signature, dict) or not isinstance(names, dict):
        return ["the certificate is incomplete"]
    problem = _signature_problem(body, signature)
    if problem:
        return [problem]
    found = []
    try:
        promised = body["commitments"]
        for label, entry in names.items():
            if promised.get(label) != commitment(entry["salt"], entry["value"]):
                found.append(f"the name {label} is not the one that was signed")
        answers = [(body[name]["done"], body[name]["total"]) for name in ANSWERS]
        expected = result_of(answers, len(body["open"]), len(body["exceptions"]))
        if body["result"] != expected:
            found.append(f"the result says {body['result']} but the numbers give {expected}")
        if key and body["signer"]["fingerprint"] != key:
            found.append("not signed with the expected key")
        if body.get("withdrawn"):
            found.append("withdrawn: the migration it describes was undone")
    except (KeyError, TypeError, AttributeError):
        found.append("the certificate is incomplete")
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m av_plugin_sdk.certificate",
                                     description="Check a Migration Integrity Certificate.")
    parser.add_argument("file", type=Path)
    parser.add_argument("--key", help="fingerprint the signer must have")
    options = parser.parse_args(argv)
    try:
        document = json.loads(options.file.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        print(f"cannot read {options.file}: {exc}", file=sys.stderr)
        return 2
    problems = check(document, key=options.key)
    for problem in problems:
        print(problem)
    if problems:
        return 1
    body = document["body"]
    print(f"unchanged and signed by {body['signer']['fingerprint']}: {body['result']}")
    return 0


if __name__ == "__main__":  # pragma: no cover - the module entry point
    sys.exit(main())
