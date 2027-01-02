"""Short paths of the pure rules, the node certificates and the quiet mode text."""
from __future__ import annotations

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from av_core import outputmode
from av_engine import quiet
from av_areas.system.command import quiet as cmd_quiet
from av_driver.rules import capability, coalesce, lifecycle
from av_engine import fabric


def test_a_run_of_events_is_the_steps_one_after_another():
    state, effects = coalesce.run(coalesce.INIT, ["join", "join", "leave", "finish", "finish", "leave"])
    assert state == (0, False) and effects == ["start", "none", "none", "deliver", "none", "none"]
    assert lifecycle.run(["install", "enable", "start", "switch_off", "start", "switch_on", "start", "idle_exit"]) == ("active", False, False)
    assert lifecycle.step((lifecycle.ACTIVE, True, False), "crash") == (lifecycle.ACTIVE, False, False)
    with pytest.raises(ValueError):
        lifecycle.step(lifecycle.INIT, "nothing")
    assert capability.negotiate((1, 4), (1, 2)) == (1, 2) and capability.negotiate((1, 0), (2, 0)) is None


def test_quiet_status_says_why_until_when_and_for_which_programs(monkeypatch, capsys):
    monkeypatch.setattr(quiet, "status", lambda: {"active": True, "mode": "on", "reasons": ["a game"], "until": 1000,
                                                  "programs": ["game.exe"]})
    monkeypatch.setattr(outputmode, "current_output_mode", lambda: "text")
    cmd_quiet._show("quiet status")
    text = capsys.readouterr().out
    assert "because of a game" in text and "until " in text and "your programs: game.exe" in text


def test_a_node_needs_an_elliptic_curve_key():
    authority_cert, authority_key = fabric.new_authority()
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()
    with pytest.raises(ValueError, match="EC key"):
        fabric.certify(authority_cert, authority_key, public)
    assert not fabric.signed_by(fabric.new_authority()[0], authority_cert)
    ca = x509.load_pem_x509_certificate(authority_cert.encode())

    class Without:
        extensions = x509.Extensions([])

        def public_key(self):
            return ca.public_key()

    assert fabric._issuer_key_id(Without()).key_identifier
