"""A group's membership: what is refused, who is forgotten, and what a registry is asked."""
from __future__ import annotations

import pytest

from av_driver.errors import DriverError
from av_driver.fabric import group
from av_sdk import storage

ADDRESS = "127.0.0.1:47111"


def test_a_group_is_made_once_with_a_sensible_number_of_copies():
    with pytest.raises(DriverError, match="in no group"):
        group.new_token()
    with pytest.raises(DriverError, match="1 to 3 copies"):
        group.create("owner", ADDRESS, copies=4)
    group.create("owner", ADDRESS)
    with pytest.raises(DriverError, match="in a group already"):
        group.create("owner", ADDRESS)
    with pytest.raises(DriverError, match="in a group already"):
        group.join_registry("http://r", "n", ADDRESS)


def test_tokens_members_and_refusals():
    group.create("owner", ADDRESS)
    token = group.new_token(clock=lambda: 100.0)
    assert group.read_token(token)["address"] == ADDRESS
    for broken in ("nothing", group.PREFIX + "###", group.PREFIX + "e30"):
        with pytest.raises(DriverError, match="not a fabric token"):
            group.read_token(broken)
    group.new_token(clock=lambda: 10_000.0)
    assert len(group.load()["tokens"]) == 1  # the expired one went

    owner = group.OwnerAuthority(clock=lambda: 10_001.0)
    secret = group.read_token(group.new_token(clock=lambda: 10_000.0))["secret"]
    with pytest.raises(DriverError, match="not a node key"):
        owner.join(secret, "other", ADDRESS, "not a key")
    with pytest.raises(DriverError, match="used up or too old"):
        owner.join("wrong", "other", ADDRESS, "not a key")
    with pytest.raises(DriverError, match="not a member"):
        owner.heartbeat("0" * 64, ADDRESS)
    with pytest.raises(DriverError, match="no other node"):
        owner.revoke("owner")
    with pytest.raises(DriverError, match="not shared"):
        owner.shared("p")

    authority = storage.fabric_authority()
    joined = owner.join(group.read_token(group.new_token(clock=lambda: 10_000.0))["secret"], "owner",
                        "127.0.0.1:47112", authority.new_node_key()[1])
    assert joined["name"] == "owner-2" and len(joined["members"]) == 2
    late = group.members(group.load(), clock=lambda: 10_001.0 + 10**6)
    assert [m["name"] for m in late] == ["owner"] and "owner-2" not in [m["name"] for m in late]
    group.forget()
    assert group.load() is None


def test_what_a_registry_group_asks_and_remembers(monkeypatch):
    asked: list[tuple] = []
    member = {"name": "n", "address": ADDRESS, "fingerprint": "f", "revoked": False, "silent_seconds": 1}
    answers = {"/api/fabric/join": {"certificate": storage.fabric_authority().new_authority()[0], "authority": "ca",
                                    "grant_key": "k", "members": [member]},
               "/api/fabric/heartbeat": {"members": [member]}, "/api/fabric/grant": {"token": "t"},
               "/api/fabric/commits/c": {"objects": ["a"]}, "/api/fabric/members/n": {}}

    def registry(url, token, path, body, method, params):
        asked.append((method, path))
        return answers[path]

    monkeypatch.setattr(storage, "fabric_registry", registry)
    state = group.join_registry("http://r", "n", ADDRESS, token="t")
    assert state["role"] == "registry" and state["members"]["n"]["silent"] == 1
    there = group.RegistryAuthority("http://r", "t")
    assert there.heartbeat("n", ADDRESS) == [member]
    assert there.grant("p", "c") == {"token": "t"} and there.holds("p", "c") == ["a"]
    there.revoke("n")
    assert [method for method, _ in asked] == ["POST", "POST", "POST", "GET", "DELETE"]
    group.remember([{**member, "name": "m"}])
    listed = group.members(group.load())
    assert listed[0]["name"] == "m" and listed[0]["state"]
