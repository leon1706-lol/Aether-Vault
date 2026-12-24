"""Company rules on a mount of a registry project: allowed modes, signed commits, and what gets reported."""
from __future__ import annotations

import pytest

from av_driver.errors import DriverError
from av_driver.fs import manager


class Registry:
    def __init__(self, rules, signed=False):
        self.rules, self.signed, self.events = rules, signed, []

    def driver_policy(self):
        return self.rules

    def commit_signed(self, commit):
        return self.signed

    def driver_event(self, event):
        self.events.append(event)
        return True


def test_modes_and_signatures():
    assert manager.company_rules(Registry({}), "overlay", "c") == {}
    assert manager.company_rules(Registry({"modes": ["read-only", "new-mode"]}), "read-only", "c")
    with pytest.raises(DriverError, match="mode overlay is not allowed"):
        manager.company_rules(Registry({"modes": ["read-only"]}), "overlay", "c")
    assert manager.company_rules(Registry({"signed_only": True}, signed=True), "read-only", "c")
    unsigned = Registry({"signed_only": True, "audit_mounts": True})
    with pytest.raises(DriverError, match="not signed"):
        manager.company_rules(unsigned, "read-only", "c")
    assert [e["event"] for e in unsigned.events] == ["denied"]
    with pytest.raises(DriverError, match="not signed"):  # every version at once cannot be checked
        manager.company_rules(Registry({"signed_only": True}, signed=True), "read-only", "")
