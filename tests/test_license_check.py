"""The offline license check on its own: exact borders of dates and length, and the key's encoding."""
import json
from datetime import datetime, timedelta

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from av_server import license_check

PRIVATE = Ed25519PrivateKey.generate()
KEYS = {"t": PRIVATE.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()}
START = datetime(2026, 1, 1)


def key(length: timedelta) -> str:
    return license_check.sign(license_check.build_payload(
        key_id="t", license_id="lic", firm="Acme", plan="team", users=3, features=[], start=START,
        end=START + length), PRIVATE)


def reason(text: str, now: datetime = START) -> str:
    with pytest.raises(license_check.LicenseError) as error:
        license_check.verify(text, now, keys=KEYS)
    return error.value.reason


def test_a_key_runs_at_most_366_days_and_must_end_after_it_starts():
    assert license_check.read(key(timedelta(days=366)), KEYS)["id"] == "lic"
    assert reason(key(timedelta(days=366, seconds=1))) == "too_long"
    assert reason(key(timedelta())) == "too_long"


def test_a_key_is_valid_from_its_first_moment_and_not_at_its_end():
    month = key(timedelta(days=30))
    assert license_check.verify(month, START, keys=KEYS)["firm"] == "Acme"
    assert reason(month, START - timedelta(seconds=1)) == "not_yet_valid"
    assert license_check.verify(month, START + timedelta(days=30, seconds=-1), keys=KEYS)
    assert reason(month, START + timedelta(days=30)) == "expired"


def test_the_encoding_is_stable_and_reads_every_length():
    for size in range(9):
        data = bytes(range(size))
        assert license_check._unb64(license_check._b64(data)) == data
    payload = license_check._unb64(key(timedelta(days=1)).split(".")[1]).decode()
    assert payload == json.dumps(json.loads(payload), sort_keys=True, separators=(",", ":"))


def test_another_prefix_and_wrong_field_types_are_malformed():
    assert reason("AVLIC2." + key(timedelta(days=1)).split(".", 1)[1]) == "malformed"
    good = license_check.read(key(timedelta(days=1)), KEYS)
    payload = {k: v for k, v in good.items() if k not in ("starts_at", "ends_at")}
    for field, wrong in (("id", "not allowed!"), ("users", "3"), ("plan", 1), ("firm", None)):
        assert reason(license_check.sign({**payload, field: wrong}, PRIVATE)) == "malformed", field
