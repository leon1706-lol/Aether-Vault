"""Planted secrets are found and blanked; a finding never holds the value."""
from __future__ import annotations

import io

import pytest

from python.av_integrations.migration import privacy

# put together here so that no scanner of this repository takes them for real ones
PLANTED = {
    "aws access key": "AKIA" + "Q7" * 8,
    "github token": "ghp_" + "a1B2" * 9,
    "hugging face token": "hf_" + "abcd" * 8,
    "slack token": "xoxb-" + "1234567890-abc",
    "google api key": "AIza" + "x1" * 17 + "y",
    "api key": "sk-" + "Ab3_" * 9,
    "web token": "eyJ" + "hbGciOiJI" + ".eyJ" + "zdWIiOiIx" + "." + "c2lnbmF0dXJl",
    "password in an address": "s3cr3tpw",
    "password or token setting": "hunter2hunter2",
}
LINES = {
    "password in an address": "url = postgres://svc:{}@db:5432/x",
    "password or token setting": 'password: "{}"',
}


def found(data: bytes, path="a.txt", **options):
    return privacy.scan(path, io.BytesIO(data), **options)


def blanked(data: bytes) -> tuple[int, bytes]:
    out = io.BytesIO()
    return privacy.redact(io.BytesIO(data), out), out.getvalue()


@pytest.mark.parametrize("kind", PLANTED)
def test_each_kind_is_found_and_blanked(kind):
    value = PLANTED[kind]
    data = ("first\n" + LINES.get(kind, "here {} there").format(value) + "\nlast\n").encode()
    hits = found(data)
    assert [(f.line, f.kind, f.secret) for f in hits] == [(2, kind, True)]
    assert value not in repr(hits)
    count, clean = blanked(data)
    assert count == 1 and value.encode() not in clean and privacy.REMOVED in clean
    assert clean.startswith(b"first\n") and clean.endswith(b"\nlast\n")


def test_private_keys_over_several_lines():
    begin, end = "-----BEGIN RSA PRIVATE " + "KEY-----", "-----END RSA PRIVATE " + "KEY-----"
    data = f"a\n{begin}\nMIIEowIBAAKCAQEA\nqwerty\n{end}\nb\n".encode()
    assert [(f.line, f.kind) for f in found(data)] == [(2, "private key")]
    count, clean = blanked(data)
    assert count == 1 and b"MIIE" not in clean and b"qwerty" not in clean
    assert clean.startswith(b"a\n") and clean.endswith(b"\nb\n")
    one_line = f'{{"k": "{begin}\\nMIIE\\n{end}", "n": 1}}'.encode()
    count, clean = blanked(one_line)
    assert count == 1 and b"MIIE" not in clean and clean.endswith(b'", "n": 1}')
    count, clean = blanked(f"{begin}\nMIIE\n".encode())  # never closed: everything after it goes
    assert count == 1 and b"MIIE" not in clean


def test_placeholders_references_and_binary_files_are_left_alone():
    for line in ('password = "changeme123"', 'token: "${API_TOKEN}"', 'secret="xxxxxxxxxx"', "api_key = 'your_key_here'",
                 "https://user:$PASSWORD@host/x"):
        assert found(line.encode(), personal=False) == [], line
    assert found(b"\0\1" + PLANTED["aws access key"].encode()) == []


def test_personal_data_is_a_hint_and_stops_nothing():
    data = (b"name,e_mail,phone,score\n"
            b"Ada,ada@example.org,+49 30 1234567,3\n"
            b"Bo,x,DE89 3704 0044 0532 0130 00,DE00 1234 5678 9012 3456 78\n")
    hits = found(data, "people.csv")
    assert [(f.line, f.kind) for f in hits] == [
        (1, "column 'name'"), (1, "column 'email'"), (1, "column 'phone'"), (2, "e-mail address"),
        (2, "phone number"), (3, "bank account number")]
    assert not any(f.secret for f in hits) and not privacy.waits(hits, "stop")
    assert found(data, "people.csv", personal=False) == []
    assert blanked(data) == (0, data)


def test_a_line_longer_than_one_piece(monkeypatch):
    monkeypatch.setattr(privacy, "PIECE", 64)
    value = PLANTED["aws access key"]
    data = (("word " * 30) + value + " " + ("more " * 30) + "\nsecond " + value + "\n").encode()
    assert [f.line for f in found(data)] == [1, 2]
    count, clean = blanked(data)
    assert count == 2 and value.encode() not in clean
    assert clean.replace(privacy.REMOVED, value.encode()) == data
    unbroken = b"z" * 200 + b"\n"
    assert blanked(unbroken) == (0, unbroken)


def test_waits_only_when_nothing_says_what_to_do():
    secret = [privacy.Finding("a", 1, "api key")]
    assert privacy.waits(secret, "stop")
    assert not any(privacy.waits(secret, action) for action in ("exclude", "redact", "import"))
    with pytest.raises(ValueError):
        privacy.waits(secret, "ignore")


def test_one_secret_that_two_patterns_see_counts_once():
    data = ('token = "' + PLANTED["github token"] + '"\n').encode()
    assert len(found(data)) == 1
    assert blanked(data)[0] == 1



@pytest.mark.parametrize("ends", [True, False])
def test_what_shares_a_line_with_a_private_key_is_found_and_blanked(ends):
    begin, end = b"-----BEGIN " + b"PRIVATE KEY-----", b"-----END " + b"PRIVATE KEY-----"
    setting = b'client_secret="' + b"s3cr3t" * 3 + b'"'
    line = setting + b" " + begin + b"MIIB" + ((end + b" " + setting) if ends else b"") + b"\n"
    found = [f.kind for f in privacy.scan("a.json", io.BytesIO(line), personal=False)]
    assert found.count("password or token setting") == (2 if ends else 1) and "private key" in found
    clean = io.BytesIO()
    privacy.redact(io.BytesIO(line), clean)
    assert b"s3cr3t" not in clean.getvalue() and b"MIIB" not in clean.getvalue() and clean.getvalue().endswith(b"\n")
