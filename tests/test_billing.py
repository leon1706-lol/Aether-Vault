"""Billing with both providers against the fake APIs: checkout, verified notifications (repeated, late, out of
order), users, failed payments, refunds, storage by use and the founding discount."""
import json
import re
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

from test_accounts import api, bearer, deliver, inbox, sql  # noqa: F401
from test_server import client, db, server_module, tenancy_enforced  # noqa: F401
from test_trial_and_jobs import cloud, member, on_clock, push  # noqa: F401
from python.av_server import plan_state  # noqa: E402
from python.av_areas.accounts.server.billing import base, fake, programs, service  # noqa: E402
from python.av_areas.accounts.server.billing import paddle, stripe  # noqa: E402,F401

SECRET = "whsec_test"
GB = 1_000_000_000
NOW = int(time.time()) - 600  # a provider's events lie in the past; a refund ends access at its own time
MONTH = 30 * 86400


class Shop:
    """One provider plus the notifications it would send."""

    def __init__(self, provider, app, state):
        self.provider, self.app, self.state = provider, app, state
        self.sent = 0

    def send(self, payload, secret=SECRET, at=None):
        body, headers = fake.signed(self.provider, payload, secret, at)
        return self.app.post(f"/api/billing/webhook/{self.provider}", content=body, headers=headers)

    def _envelope(self, kind, data, when, event_id=None):
        self.sent += 1
        event_id = event_id or f"evt_{self.sent}_{kind}"
        if self.provider == "stripe":
            return {"id": event_id, "type": kind, "created": when, "data": {"object": data}}
        stamp = datetime.fromtimestamp(when, timezone.utc).isoformat()
        return {"event_id": event_id, "event_type": kind, "occurred_at": stamp, "data": data}

    def subscription(self, ref, items, status="active", when=None, start=None, cancel=False, event_id=None):
        when, start = when or NOW, start or NOW
        if self.provider == "stripe":
            data = {"id": "sub_1", "customer": "cus_1", "status": status, "metadata": {"av_ref": ref},
                    "cancel_at_period_end": cancel,
                    "items": {"data": [{"price": {"id": p}, "quantity": q, "current_period_start": start,
                                        "current_period_end": start + MONTH} for p, q in items]}}
            return self._envelope("customer.subscription.updated", data, when, event_id)
        iso = lambda t: datetime.fromtimestamp(t, timezone.utc).isoformat()  # noqa: E731
        data = {"id": "sub_1", "customer_id": "cus_1", "status": status, "custom_data": {"av_ref": ref},
                "items": [{"price": {"id": p}, "quantity": q} for p, q in items],
                "current_billing_period": {"starts_at": iso(start), "ends_at": iso(start + MONTH)},
                "scheduled_change": {"action": "cancel", "effective_at": iso(start + MONTH)} if cancel else None}
        return self._envelope("subscription.updated", data, when, event_id)

    def payment(self, ok, when):
        if self.provider == "stripe":
            data = {"customer": "cus_1", "parent": {"subscription_details": {"subscription": "sub_1"}}}
            return self._envelope("invoice.paid" if ok else "invoice.payment_failed", data, when)
        data = {"subscription_id": "sub_1", "customer_id": "cus_1"}
        return self._envelope("transaction.completed" if ok else "transaction.payment_failed", data, when)

    def refund(self, when, partial=False):
        if self.provider == "stripe":
            return self._envelope("charge.refunded", {"customer": "cus_1", "refunded": not partial}, when)
        return self._envelope("adjustment.updated", {
            "subscription_id": "sub_1", "customer_id": "cus_1", "action": "refund", "status": "approved",
            "type": "partial" if partial else "full"}, when)

    def items(self):
        """The items of the last checkout or change, as the provider got them."""
        for method, path, data in reversed(self.state.calls):
            if self.provider == "paddle" and "items" in data:
                return [(i["price_id"], i["quantity"]) for i in data["items"] if "price_id" in i]
            found = {}
            for key, value in data.items():
                match = re.match(r"(?:line_)?items\[(\d+)\]\[(price|quantity|id|deleted)\]", key)
                if match:
                    found.setdefault(match.group(1), {})[match.group(2)] = value
            if found:
                return [(i.get("price") or i["id"][3:], int(i["quantity"])) for i in found.values()
                        if not i.get("deleted")]
        return []


@pytest.fixture(params=["stripe", "paddle"])
def shop(request, cloud, monkeypatch):  # noqa: F811
    state = fake.State()
    monkeypatch.setattr(base, "transport", fake.transport(state))
    for name, value in {"AV_BILLING_MODE": "sandbox", "AV_BILLING_PROVIDER": request.param,
                        "AV_STRIPE_SECRET_KEY": "sk_test_x", "AV_STRIPE_WEBHOOK_SECRET": SECRET,
                        "AV_PADDLE_API_KEY": "pdl_sdbx_apikey_x", "AV_PADDLE_WEBHOOK_SECRET": SECRET,
                        "AV_PADDLE_PRODUCT_ID": "pro_x"}.items():
        monkeypatch.setenv(name, value)
    return Shop(request.param, cloud, state)


def checkout(shop, tokens, plan="team", **extra):
    body = {"plan": plan, "buyer": "company", "country": "DE", "company": {"name": "Acme"}, **extra}
    return shop.app.post("/api/billing/checkout", json=body, headers=bearer(tokens))


def buy(shop, email="boss@example.org", plan="team", users=2, **extra):
    """A paid workspace: (tokens, subscription row id)."""
    tokens = member(shop.app, email)
    answer = checkout(shop, tokens, plan, users=users, **extra)
    assert answer.status_code == 200, answer.text
    ref = sql("SELECT id FROM subscriptions WHERE status = 'pending'")[0][0]
    assert shop.send(shop.subscription(ref, shop.items())).json() == {"result": "applied"}
    plan_state.forget()
    return tokens, ref


def status(shop, tokens):
    plan_state.forget()
    return shop.app.get("/api/billing/status", headers=bearer(tokens)).json()


def post(shop, tokens, route, body):
    plan_state.forget()
    return shop.app.post(f"/api/billing/{route}", json=body, headers=bearer(tokens))


def test_the_plan_changes_only_with_the_notification(shop):
    tokens = member(shop.app, "boss@example.org")
    answer = checkout(shop, tokens, users=3).json()
    assert answer["url"].startswith("https://") and answer["net_cents"] == 3 * 1050  # founding: 30% off 15 EUR
    assert status(shop, tokens)["subscription"] is None
    ref = sql("SELECT id FROM subscriptions")[0][0]
    shop.send(shop.subscription(ref, shop.items()))
    now = status(shop, tokens)
    assert now["plan"] == "team" and now["source"] == "subscription" and now["subscription"]["users"] == 3
    assert now["storage_limit_bytes"] == 750 * GB and now["subscription"]["discount_percent"] == 30
    assert sql("SELECT confirmed_at FROM discount_slots")[0][0] is not None
    assert push(shop.app, tokens, b"weights").status_code == 201
    assert checkout(shop, tokens).json()["detail"]["error"] == "already_subscribed"


def test_a_private_buyer_consents_and_sees_the_price_with_vat(shop, inbox):  # noqa: F811
    tokens = member(shop.app, "me@example.org")
    refused = checkout(shop, tokens, "pro", buyer="private", company=None)
    assert refused.json()["detail"]["error"] == "withdrawal_consent_required"
    sql("INSERT INTO discount_slots (id, program, slot, workspace_id, reserved_at, confirmed_at) "
        "SELECT 's' || n, 'founding', n, '00000000-0000-0000-0000-000000000001', now(), now() FROM generate_series(1, 50) n")
    answer = checkout(shop, tokens, "pro", buyer="private", company=None, withdrawal_consent=True).json()
    assert answer["net_cents"] == 800 and answer["gross_cents"] == 952 and answer["discount_percent"] == 0
    shop.send(shop.subscription(sql("SELECT id FROM subscriptions")[0][0], shop.items()))
    deliver(shop.app)
    assert any(to == "me@example.org" and "Pro subscription" in body for to, body in inbox.messages)


def test_checkout_refusals(shop, monkeypatch):
    tokens = member(shop.app, "boss@example.org", verified=False)
    assert checkout(shop, tokens).json()["detail"]["error"] == "email_not_verified"
    sql("UPDATE accounts SET email_verified_at = now()")
    for body, error in (({"plan": "gold"}, "invalid_field"), ({"plan": "enterprise_plus"}, "contact_us"),
                        ({"buyer": "cat"}, "invalid_field"), ({"country": "Germany"}, "invalid_field"),
                        ({"company": {}}, "invalid_field"), ({"users": 6}, "too_many_users"),
                        ({"users": "three"}, "invalid_field")):
        assert checkout(shop, tokens, **{"plan": "team", **body}).json()["detail"]["error"] == error, body
    monkeypatch.delenv("AV_STRIPE_SECRET_KEY" if shop.provider == "stripe" else "AV_PADDLE_API_KEY")
    assert checkout(shop, tokens).json()["detail"]["error"] == "billing_not_configured"
    monkeypatch.setenv("AV_STRIPE_SECRET_KEY", "sk_live_" + "x")  # a live key in sandbox mode
    monkeypatch.setenv("AV_PADDLE_API_KEY", "pdl_live_" + "x")
    assert checkout(shop, tokens).json()["detail"]["error"] == "billing_key_wrong_mode"
    monkeypatch.setenv("AV_BILLING_MODE", "off")
    assert checkout(shop, tokens).json()["detail"]["error"] == "billing_off"
    assert sql("SELECT count(*) FROM subscriptions")[0][0] == 0


def test_a_provider_outage_leaves_nothing_behind(shop):
    tokens = member(shop.app, "boss@example.org")
    shop.state.fail = True
    assert checkout(shop, tokens).status_code == 502
    assert sql("SELECT count(*) FROM subscriptions")[0][0] == 0
    assert sql("SELECT count(*) FROM discount_slots")[0][0] == 0


def test_forged_repeated_and_late_notifications(shop):
    tokens, ref = buy(shop)
    items = shop.items()
    assert shop.send(shop.subscription(ref, items), secret="wrong").status_code == 400
    assert shop.send(shop.subscription(ref, items), at=NOW - 3600).status_code == 400
    again = shop.subscription(ref, items, when=NOW + 10, event_id="evt_same")
    assert shop.send(again).json()["result"] == "applied"
    assert shop.send(again).json()["result"] == "duplicate"
    older = shop.subscription(ref, items, status="past_due", when=NOW - 100)
    assert shop.send(older).json()["result"] == "stale"
    assert status(shop, tokens)["subscription"]["status"] == "active"
    stranger = shop.subscription("unknown", items, when=NOW + 20)
    sql("UPDATE subscriptions SET provider_subscription_id = 'other', provider_customer_id = 'other'")
    assert shop.send(stranger).json()["result"] == "unknown"
    assert shop.send(shop._envelope("something.else", {}, NOW)).json()["result"] == "ignored"
    broken = shop.app.post(f"/api/billing/webhook/{shop.provider}", content=b"not json",
                           headers=fake.signed(shop.provider, {}, SECRET)[1])
    assert broken.status_code == 400
    assert shop.app.post("/api/billing/webhook/nobody", content=b"{}").status_code == 404


def test_users_go_up_at_once_and_down_at_renewal(shop):
    tokens, ref = buy(shop, users=2)
    assert post(shop, tokens, "users", {"users": 6}).json()["detail"] == {
        "error": "too_many_users", "offer": "enterprise", "max_users": 5}
    assert post(shop, tokens, "users", {"users": 4}).json()["when"] == "now"
    assert status(shop, tokens)["subscription"]["users"] == 2  # until the provider confirms
    shop.send(shop.subscription(ref, shop.items(), when=NOW + 10))
    assert status(shop, tokens)["subscription"]["users"] == 4
    assert post(shop, tokens, "users", {"users": 3}).json()["when"] == "period_end"
    assert status(shop, tokens)["subscription"]["pending"] == {"plan": "team", "users": 3}
    assert on_clock(shop.app, service.apply_pending_changes, 1) == 0
    assert on_clock(shop.app, service.apply_pending_changes, 30) == 1
    shop.send(shop.subscription(ref, shop.items(), when=NOW + 20))
    assert status(shop, tokens)["subscription"]["users"] == 3


def test_enterprise_shows_the_extra_cost_first(shop):
    tokens, ref = buy(shop, plan="enterprise", users=10)
    assert status(shop, tokens)["subscription"]["monthly_cents"] == 34930
    refused = post(shop, tokens, "users", {"users": 11})
    assert refused.json()["detail"] == {"error": "cost_confirmation_required", "extra_cents_per_month": 2030,
                                        "currency": "EUR"}
    assert post(shop, tokens, "users", {"users": 11, "confirm_cost": True, "max_users": 5}).status_code == 422
    assert post(shop, tokens, "users", {"users": 11, "confirm_cost": True, "max_users": 12}).json()["when"] == "now"
    shop.send(shop.subscription(ref, shop.items(), when=NOW + 10))
    assert status(shop, tokens)["subscription"]["users"] == 11
    assert status(shop, tokens)["subscription"]["monthly_cents"] == 36960


def test_scim_growth_stops_at_the_customers_maximum(shop):
    tokens, ref = buy(shop, plan="enterprise", users=10)
    tenant = tokens["workspace"]
    sql(f"UPDATE subscriptions SET users = 1, max_users = 2 WHERE id = '{ref}'")

    async def grow(session, now):
        return await service.grow_for_new_member(session, tenant)

    assert on_clock(shop.app, grow) is True  # one member, one seat: a second one is bought
    assert sql("SELECT users FROM subscriptions")[0][0] == 2
    assert on_clock(shop.app, grow) is False


def test_upgrade_downgrade_and_members_that_do_not_fit(shop):
    tokens, ref = buy(shop, users=2)
    assert post(shop, tokens, "plan", {"plan": "gold"}).status_code == 422
    assert post(shop, tokens, "plan", {"plan": "enterprise"}).json()["when"] == "now"
    shop.send(shop.subscription(ref, shop.items(), when=NOW + 10))
    assert status(shop, tokens)["subscription"]["plan"] == "enterprise"
    down = post(shop, tokens, "plan", {"plan": "pro"}).json()
    assert down["when"] == "period_end" and down["storage_over_included_bytes"] == 0
    for n in range(2):
        sql("INSERT INTO users (id, tenant_id, username, source, status, created_at) VALUES "
            f"('u{n}', '{tokens['workspace']}', 'extra{n}', 'local', 'active', now())")
    assert post(shop, tokens, "plan", {"plan": "pro"}).json()["detail"]["error"] == "remove_members"


def test_a_failed_payment_gives_seven_days_then_read_only(shop):
    tokens, ref = buy(shop)
    shop.send(shop.payment(False, NOW + 10))
    assert status(shop, tokens)["access"] == "grace"
    assert push(shop.app, tokens, b"still").status_code == 201
    sql("UPDATE subscriptions SET failed_at = now() - interval '8 days'")
    assert status(shop, tokens)["access"] == "read_only"
    assert push(shop.app, tokens, b"no").json()["detail"] == {"error": "plan_required", "reason": "subscription_ended"}
    shop.send(shop.payment(True, NOW + 20))
    assert status(shop, tokens)["access"] == "active"


def test_cancel_ends_with_the_paid_month_and_a_refund_at_once(shop):
    tokens, ref = buy(shop)
    assert post(shop, tokens, "portal", {}).json()["url"].startswith("https://")
    assert post(shop, tokens, "cancel", {}).json()["ends_at"]
    assert status(shop, tokens)["access"] == "active"
    shop.send(shop.subscription(ref, shop.items(), when=NOW + 10, cancel=True))
    assert status(shop, tokens)["subscription"]["ends_at"]
    shop.send(shop.refund(NOW + 20, partial=True))
    assert status(shop, tokens)["access"] == "active"
    shop.send(shop.refund(NOW + 30))
    after = status(shop, tokens)
    assert after["access"] == "read_only" and after["subscription"] is None
    assert shop.send(shop.subscription(ref, shop.items(), when=NOW + 40)).json()["result"] == "stale"
    assert sql("SELECT count(*) FROM audit_log WHERE action = 'billing.alert'")[0][0] == 1
    assert post(shop, tokens, "cancel", {}).json()["detail"]["error"] == "no_subscription"


def test_extra_storage_is_reported_once_and_capped(shop):
    tokens, ref = buy(shop, users=1)
    assert post(shop, tokens, "storage-limit", {"cents": -1}).status_code == 422
    assert post(shop, tokens, "storage-limit", {"cents": 500}).json()["storage_cap_cents"] == 500
    today = datetime.now(timezone.utc).date()
    sql(f"INSERT INTO usage_daily (tenant_id, day, bytes) VALUES ('{tokens['workspace']}', '{today}', {350 * GB})")
    sql("UPDATE subscriptions SET period_start = now() - interval '29 days', period_end = now() + interval '1 day'")
    shop.state.fail = True
    assert on_clock(shop.app, service.report_usage) == 0
    shop.state.fail = False
    assert on_clock(shop.app, service.report_usage) == 1
    assert on_clock(shop.app, service.report_usage) == 0
    charged = [data for _, path, data in shop.state.calls if "invoiceitems" in path or path.endswith("/charge")]
    amount = charged[-1]["amount"] if shop.provider == "stripe" else charged[-1]["items"][0]["price"]["unit_price"]["amount"]
    assert int(amount) == 300  # 100 GB over the included 250, 3 cents each, under the 500 maximum


def test_storage_warnings_at_80_and_100_percent(shop, inbox):  # noqa: F811
    tokens, _ = buy(shop, users=1)
    tenant = tokens["workspace"]
    sql(f"INSERT INTO tenant_usage (tenant_id, bytes, updated_at) VALUES ('{tenant}', {210 * GB}, now())")
    assert on_clock(shop.app, service.warn_storage) == 1
    assert on_clock(shop.app, service.warn_storage) == 0
    sql(f"UPDATE tenant_usage SET bytes = {250 * GB}")
    assert on_clock(shop.app, service.warn_storage) == 1
    deliver(shop.app)
    assert sum("storage" in body.lower() and to == "boss@example.org" for to, body in inbox.messages) >= 2
    on_clock(shop.app, service.hourly)


def test_live_mode_needs_the_launch_check_and_off_needs_nothing(cloud, monkeypatch):  # noqa: F811
    async def start(session, now):
        await service.assert_can_start(session)
        return True

    assert on_clock(cloud, start) is True
    assert on_clock(cloud, service.hourly) is None
    monkeypatch.setenv("AV_BILLING_MODE", "live")
    with pytest.raises(RuntimeError, match="launch-check"):
        on_clock(cloud, start)
    sql("INSERT INTO price_book (key, data, updated_at) VALUES ('launch_check', '{\"passed\": true}', now())")
    assert on_clock(cloud, start) is True
    for variable, value in (("AV_BILLING_MODE", "free"), ("AV_BILLING_PROVIDER", "cash")):
        monkeypatch.setenv(variable, value)
        with pytest.raises(RuntimeError):
            on_clock(cloud, start)
        monkeypatch.setenv("AV_BILLING_MODE", "off")


def test_no_live_payment_key_is_in_the_repository():
    root = Path(__file__).resolve().parents[1]
    found = subprocess.run(["git", "grep", "-lE", r"(sk|rk)_live_[A-Za-z0-9]{10,}|pdl_live_apikey_[A-Za-z0-9]{10,}|whsec_[A-Za-z0-9]{24,}"],
                           cwd=root, capture_output=True, text=True)
    assert found.stdout == "", found.stdout


# --- referral, academic and startup programs, services ------------------------------------------------

def other(payload, number):
    """The same notification about another customer."""
    return json.loads(json.dumps(payload).replace('"sub_1"', f'"sub_{number}"').replace('"cus_1"', f'"cus_{number}"'))


def second_buyer(shop, email, code, number=2, when=NOW + 5, **extra):
    tokens = member(shop.app, email)
    answer = checkout(shop, tokens, users=2, referral=code, **extra)
    assert answer.status_code == 200, answer.text
    ref = sql("SELECT id FROM subscriptions WHERE status = 'pending'")[0][0]
    shop.send(other(shop.subscription(ref, shop.items(), when=when), number))
    return tokens


def granted(shop):
    paths = ("/v1/coupons", "/discounts")
    return sum(1 for method, path, _ in shop.state.calls if method == "POST" and path in paths)


def test_a_referred_friends_first_invoice_earns_both_a_free_month(shop):
    boss, _ = buy(shop)
    code = shop.app.get("/api/billing/referral", headers=bearer(boss)).json()["code"]
    assert shop.app.get("/api/billing/referral", headers=bearer(boss)).json() == {
        "code": code, "invited": 0, "paid": 0, "waiting": 0, "per_year": 12}
    assert checkout(shop, boss, referral=code).status_code == 409  # subscribed already
    plus = member(shop.app, "boss+again@example.org")
    assert checkout(shop, plus, referral=code).json()["detail"]["error"] == "referral_not_for_yourself"
    assert checkout(shop, plus, referral="nonsense").json()["detail"]["field"] == "referral"
    second_buyer(shop, "friend@example.org", code)
    assert granted(shop) == 0
    shop.send(other(shop.payment(True, NOW + 20), 2))
    assert on_clock(shop.app, programs.apply_free_months) == 2 and granted(shop) == 2
    assert on_clock(shop.app, programs.apply_free_months) == 0 and granted(shop) == 2
    seen = shop.app.get("/api/billing/referral", headers=bearer(boss)).json()
    assert (seen["invited"], seen["paid"], seen["waiting"]) == (1, 1, 0)
    # a second friend in the same month: the referrer's month waits for the next period
    second_buyer(shop, "third@example.org", code, number=3, when=NOW + 30)
    shop.send(other(shop.payment(True, NOW + 40), 3))
    assert on_clock(shop.app, programs.apply_free_months) == 1
    assert shop.app.get("/api/billing/referral", headers=bearer(boss)).json()["waiting"] == 1
    sql("UPDATE subscriptions SET period_start = now() + interval '1 day'")
    shop.state.fail = True
    assert on_clock(shop.app, programs.apply_free_months) == 0
    shop.state.fail = False
    assert on_clock(shop.app, programs.apply_free_months) == 1


def test_no_reward_for_the_same_payer_the_same_device_or_past_the_yearly_cap(shop):
    boss, _ = buy(shop)
    code = shop.app.get("/api/billing/referral", headers=bearer(boss)).json()["code"]
    second_buyer(shop, "same-card@example.org", code, number=2)
    sql("UPDATE subscriptions SET provider_customer_id = 'cus_1'")
    shop.send(other(shop.payment(True, NOW + 20), 2))
    assert sql("SELECT count(*) FROM referrals WHERE rewarded_at IS NOT NULL")[0][0] == 0
    twin = member(shop.app, "twin@example.org")
    for email in ("boss@example.org", "twin@example.org"):
        sql(f"INSERT INTO devices (id, account_id, machine_hash, last_seen_at) SELECT "
            f"'d-{email}', id, 'same-machine', now() FROM accounts WHERE email = '{email}'")
    assert checkout(shop, twin, referral=code).json()["detail"]["error"] == "referral_not_for_yourself"
    sql("INSERT INTO referrals (id, code, referrer_account_id, rewarded_at, created_at) SELECT 'old' || n, 'x', id, "
        "now(), now() FROM accounts, generate_series(1, 12) n WHERE email = 'boss@example.org'")
    sql("UPDATE referrals SET referrer_applied_at = now(), friend_applied_at = now() WHERE code = 'x'")
    second_buyer(shop, "thirteenth@example.org", code, number=3, when=NOW + 30)
    shop.send(other(shop.payment(True, NOW + 40), 3))
    assert on_clock(shop.app, programs.apply_free_months) == 1  # only the friend's month


def test_academic_and_startup_discounts_start_and_end_on_a_running_subscription(shop, monkeypatch, tmp_path):
    boss, ref = buy(shop)
    sql("DELETE FROM discount_slots")
    sql("UPDATE subscriptions SET discount_percent = 0")
    asked = post(shop, boss, "programs", {"program": "academic", "note": "lab"}).json()
    assert asked["granted"] is False and asked["ticket"]
    assert post(shop, boss, "programs", {"program": "gold"}).status_code == 422
    listed = tmp_path / "domains.txt"
    monkeypatch.setenv("AV_ACADEMIC_DOMAINS_FILE", str(listed))
    assert post(shop, boss, "programs", {"program": "academic"}).json()["granted"] is False  # no file yet
    listed.write_text("example.org\n", encoding="utf-8")
    assert post(shop, boss, "programs", {"program": "academic"}).json() == {"granted": True, "percent": 50}
    assert post(shop, boss, "programs", {"program": "academic"}).json()["detail"]["error"] == "already_granted"
    assert status(shop, boss)["subscription"]["discount_percent"] == 50
    sql("UPDATE discounts SET ends_at = now() - interval '1 day'")
    on_clock(shop.app, programs.hourly)
    assert status(shop, boss)["subscription"]["discount_percent"] == 0
    sql("UPDATE discounts SET ends_at = NULL")
    shop.state.fail = True
    on_clock(shop.app, programs.hourly)
    assert status(shop, boss)["subscription"]["discount_percent"] == 0
    shop.state.fail = False
    monkeypatch.setenv("AV_BILLING_MODE", "off")
    on_clock(shop.app, programs.hourly)
    assert status(shop, boss)["subscription"]["discount_percent"] == 0


def test_services_are_requested_and_onboarding_is_free_once_with_enterprise(shop, inbox):  # noqa: F811
    boss, _ = buy(shop)
    assert post(shop, boss, "services", {"service": "massage"}).status_code == 422
    assert post(shop, boss, "services", {"service": "migration"}).json()["net_cents"] == 49900
    assert post(shop, boss, "services", {"service": "onboarding"}).json()["net_cents"] == 19900
    sql("UPDATE subscriptions SET plan = 'enterprise'")
    sql("DELETE FROM support_messages")
    sql("DELETE FROM support_tickets")
    assert post(shop, boss, "services", {"service": "onboarding"}).json()["net_cents"] == 0
    assert post(shop, boss, "services", {"service": "onboarding", "note": "again"}).json()["net_cents"] == 19900
    assert sql("SELECT count(*) FROM support_tickets")[0][0] == 2
