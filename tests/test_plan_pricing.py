"""Plan catalog, the price formula and the access states."""
import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from av_core import pricing
from av_server import entitlements, plan_rules
from av_server.plan_rules import ACTIVE, EXPIRED, GRACE, READ_ONLY, Source

CASES = json.loads((Path(__file__).parent / "pricing_cases.json").read_text(encoding="utf-8"))
NOW = datetime(2027, 1, 1)


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["name"])
def test_invoice_cases(case):
    bill = pricing.invoice_lines(case["plan"], case["users"], case["stored_gb"], tuple(case.get("discounts", ())), case.get("cap"))
    assert bill["total_cents"] == case["total"] == sum(line["cents"] for line in bill["lines"])


@pytest.mark.parametrize("args,kwargs", [
    (("gold", 1), {}), (("team", 6), {}), (("pro", 2), {}), (("pro", 0), {}), (("pro", True), {}), (("pro", 1, -1), {}),
    (("pro", 1, 0), {"cap": -1}), (("pro", 1, 0), {"discounts": (101,)}), (("pro", 1, 0), {"discounts": (2.5,)}),
])
def test_bad_input_is_refused(args, kwargs):
    with pytest.raises(pricing.PricingError):
        pricing.invoice_lines(*args, **kwargs)


def test_catalog_features_and_money():
    catalog = pricing.load_catalog()
    assert set(catalog["order"]) == set(catalog["plans"])
    assert "rsi" in pricing.features_of("team") and "sso" not in pricing.features_of("team")
    assert "pin" in pricing.features_of("enterprise_plus") and "sso" in pricing.features_of("enterprise_plus")
    assert pricing.is_paid("team") and pricing.is_paid("pro") and not pricing.is_paid("cooperation")
    assert pricing.with_vat(800, 1900) == 952
    assert pricing.with_vat(10_000_000, 1900) == 11_900_000
    assert pricing.included_storage_gb("team", 4) == 1000
    assert all(isinstance(p[k], int) for p in catalog["plans"].values() for k in ("base", "per_user", "overage_cents_per_gb"))


def test_entitlement_plans_follow_the_catalog():
    assert entitlements.normalize({"plan": "team"}) == {"plan": "team", "seats": 5, "features": ["audit_export", "rsi"]}
    assert entitlements.normalize({"plan": "enterprise"}) == {"plan": "enterprise", "seats": 0, "features": ["*"]}
    assert entitlements.normalize({"plan": "community"}) == {"plan": "community", "seats": 0, "features": []}
    assert entitlements.normalize({"plan": "cooperation"})["seats"] == 3
    assert entitlements.normalize({"plan": "team", "seats": 25})["seats"] == 25


def days(n, seconds=0):
    return NOW + timedelta(days=n, seconds=seconds)


@pytest.mark.parametrize("source,day_states", [
    (Source("trial", "team", ends_at=NOW), [(-1, ACTIVE), (0, READ_ONLY), (89, READ_ONLY), (90, EXPIRED)]),
    (Source("license", "enterprise", ends_at=NOW), [(-1, ACTIVE), (0, GRACE), (13, GRACE), (14, READ_ONLY), (104, EXPIRED)]),
    (Source("subscription", "pro"), [(0, ACTIVE), (1000, ACTIVE)]),
    (Source("subscription", "pro", ends_at=NOW), [(-1, ACTIVE), (0, READ_ONLY), (90, EXPIRED)]),
    (Source("subscription", "pro", failed_at=NOW), [(0, GRACE), (6, GRACE), (7, READ_ONLY), (97, EXPIRED)]),
    (Source("subscription", "pro", ends_at=days(3), failed_at=NOW), [(1, GRACE), (3, READ_ONLY)]),
])
def test_every_state_change(source, day_states):
    for offset, state in day_states:
        assert plan_rules.access_state(source, days(offset)) == state, offset


def test_the_boundary_is_exact_and_unknown_kinds_fail():
    trial = Source("trial", "team", ends_at=NOW)
    assert plan_rules.access_state(trial, days(0, -1)) == ACTIVE
    with pytest.raises(ValueError):
        plan_rules.access_state(Source("gift", "pro"), NOW)


def test_effective_plan_priority():
    trial = Source("trial", "team", ends_at=days(5))
    sub = Source("subscription", "pro")
    lic = Source("license", "enterprise", ends_at=days(5))
    pick = lambda *s, **k: plan_rules.effective_plan(list(s), NOW, **k)
    assert pick(trial, sub, lic)["source"] == "license"
    assert pick(trial, sub) == {"plan": "pro", "source": "subscription", "state": ACTIVE}
    assert pick(trial)["plan"] == "team"
    assert pick() == {"plan": "private", "source": "free", "state": ACTIVE}
    old_license = Source("license", "enterprise", ends_at=days(-30))
    assert pick(old_license, sub)["source"] == "subscription"
    assert pick(old_license) == {"plan": "enterprise", "source": "license", "state": READ_ONLY}
    assert pick(Source("trial", "team", ends_at=days(-200))) == {"plan": "private", "source": "free", "state": EXPIRED}
    for role in ("admin", "developer"):
        assert pick(old_license, platform_role=role) == {"plan": "enterprise", "source": "platform", "state": ACTIVE}


def test_a_given_catalog_is_used_and_a_source_cannot_be_changed():
    catalog = {**pricing.load_catalog(), "read_only_days": 1}
    trial = Source("trial", "team", ends_at=NOW)
    assert plan_rules.access_state(trial, days(2), catalog) == EXPIRED
    assert plan_rules.effective_plan([trial], days(2), catalog=catalog)["source"] == "free"
    with pytest.raises(AttributeError):
        trial.plan = "enterprise"
