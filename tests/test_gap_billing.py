"""The rarer paths of billing: refusals by the provider, what an hourly run skips, and the price book."""
# ruff: noqa: F811 -- pytest fixtures imported from other test modules
import asyncio
from datetime import datetime
from types import SimpleNamespace

import httpx
import pytest

from test_accounts import api, bearer, inbox, sql  # noqa: F401
from test_billing import NOW, SECRET, Shop, buy, shop, status  # noqa: F401
from test_server import client, db, server_module, tenancy_enforced  # noqa: F401
from test_trial_and_jobs import cloud, member, on_clock  # noqa: F401
from python.av_core import pricing  # noqa: E402
from python.av_areas.accounts.server import price_book  # noqa: E402
from python.av_server import mailer, plan_state  # noqa: E402
from python.av_areas.accounts.server.billing import base, fake, paddle, programs, service, stripe  # noqa: E402

DEFAULT = "00000000-0000-0000-0000-000000000001"
LATER = datetime(2027, 1, 1)


def run(coroutine):
    return asyncio.run(coroutine)


class Result:
    def __init__(self, value):
        self.value = value

    def scalar_one_or_none(self):
        return self.value

    def first(self):
        return self.value

    def scalars(self):
        return Rows(self.value if isinstance(self.value, list) else [])

    def all(self):
        return self.value or []


class Rows(list):
    def all(self):
        return list(self)


class Db:
    """Answers `execute` from a list, in order; `get` from a dict."""

    def __init__(self, *answers, objects=None):
        self.answers, self.objects, self.added = list(answers), objects or {}, []

    async def execute(self, *a, **k):
        return Result(self.answers.pop(0) if self.answers else None)

    async def get(self, model, key):
        return self.objects.get(key)

    def add(self, row):
        self.added.append(row)

    async def flush(self):
        pass


def later(value=None):
    async def call(*a, **k):
        return value

    return call


def refusing(*a, **k):
    async def call(*a, **k):
        raise base.BillingError("provider_unreachable", 502)

    return call()


def row(**over):
    values = {"id": "s1", "tenant_id": DEFAULT, "provider": "stripe", "provider_subscription_id": "sub_1",
              "provider_customer_id": "cus_1", "plan": "team", "users": 2, "status": "active", "max_users": None,
              "price": {**service.figures("team", pricing.load_catalog())}, "discount_percent": 0,
              "period_start": datetime(2026, 12, 1), "period_end": datetime(2027, 1, 1), "storage_cap_cents": 500,
              "ends_at": None, "failed_at": None, "created_at": datetime(2026, 1, 1)}
    return SimpleNamespace(**{**values, **over})


def test_user_counts_that_a_plan_cannot_take():
    catalog = pricing.load_catalog()
    for bad in (0, True, "3"):
        with pytest.raises(base.BillingError, match="invalid_users"):
            service.check_users("team", bad, 1, catalog)
    with pytest.raises(base.BillingError, match="remove_members"):
        service.check_users("enterprise", 3, 40, catalog)


def test_items_that_are_not_ours_mean_nothing(monkeypatch):
    monkeypatch.setattr(service, "_book", later(None))
    assert run(service._meaning(Db(), "stripe", [("price_x", 1)])) is None


def test_a_founding_place_is_kept_for_its_owner_and_used_once(monkeypatch):
    now = datetime(2026, 12, 1)
    assert run(service.discount_percent(Db([]), DEFAULT, "enterprise_plus", now)) == 0
    used = SimpleNamespace(confirmed_at=now, reserved_at=now)
    assert run(service._reserve_founding(Db(None, used), DEFAULT, 50, now)) is False
    waiting = SimpleNamespace(confirmed_at=None, reserved_at=datetime(2000, 1, 1))
    assert run(service._reserve_founding(Db(None, waiting), DEFAULT, 50, now)) is True and waiting.reserved_at == now


def test_hourly_billing_skips_what_has_nothing_to_do(monkeypatch):
    now = datetime(2026, 12, 31)
    assert run(service.apply_pending_changes(Db([row(price={})]), now)) == 0
    monkeypatch.setattr(service, "extra_storage_cents", later((0, 0)))
    assert run(service.report_usage(Db([row()]), now)) == 0
    monkeypatch.setattr(plan_state, "compute", later(None))
    assert run(service.warn_storage(Db([row()]), now)) == 0
    monkeypatch.setattr(mailer, "configured", lambda: False)
    run(service._tell_admins(Db(), DEFAULT))
    monkeypatch.setattr(mailer, "configured", lambda: True)
    queued = []
    monkeypatch.setattr(mailer, "queue", lambda *a, **k: queued.append(a[1]))
    admin = SimpleNamespace(email="a@example.org", locale="en")
    run(service._tell_admins(Db([admin], objects={DEFAULT: SimpleNamespace(name="Acme")}), DEFAULT))
    assert queued == ["a@example.org"]


def test_discounts_follow_what_the_workspace_holds(monkeypatch):
    now = datetime(2026, 12, 1)
    monkeypatch.setenv("AV_BILLING_MODE", "off")
    assert run(programs.sync_discount(Db(), DEFAULT, now)) is False
    monkeypatch.setenv("AV_BILLING_MODE", "sandbox")
    monkeypatch.setattr(service, "current_subscription", later(None))
    assert run(programs.sync_discount(Db(), DEFAULT, now)) is False
    percent = pricing.load_catalog()["discounts"]["founding"]["percent"]
    monkeypatch.setattr(service, "current_subscription", later(row(discount_percent=percent)))
    assert run(programs.sync_discount(Db([], 1), DEFAULT, now, removed=True)) is False  # a founder, already applied


def test_free_months_and_the_hourly_run_skip_refusals(monkeypatch):
    now = datetime(2026, 12, 1)
    referral = SimpleNamespace(id="r", referrer_account_id="a", friend_account_id="b", referrer_applied_at=None,
                               friend_applied_at=now)
    assert run(programs.apply_free_months(Db([referral], None), now)) == 0
    monkeypatch.setattr(programs, "apply_free_months", later(0))
    monkeypatch.setattr(programs, "sync_discount", refusing)
    run(programs.hourly(Db([DEFAULT]), now))


def test_a_used_referral_and_requests_reach_the_admins(monkeypatch):
    referrer = SimpleNamespace(id="a", email="a@example.org")
    friend = SimpleNamespace(id="b", email="b@other.org", platform_role=None)
    mine = SimpleNamespace(rewarded_at=datetime(2026, 1, 1))
    monkeypatch.setattr(programs, "_devices", later(set()))
    with pytest.raises(Exception, match="referral_already_used"):
        run(programs.check_referral(Db("a", mine, objects={"a": referrer}), "code", friend))
    monkeypatch.setattr(plan_state, "compute", later(None))
    monkeypatch.setattr(mailer, "configured", lambda: True)
    queued = []
    monkeypatch.setattr(mailer, "queue", lambda *a, **k: queued.append(a[1]))
    store = Db([SimpleNamespace(email="boss@example.org", locale="en")])
    run(programs._request_ticket(store, DEFAULT, friend, "A request", "text"))
    assert queued == ["boss@example.org"] and len(store.added) == 2


def test_the_price_book_creates_prices_and_mails_only_where_it_must(monkeypatch):
    monkeypatch.setenv("AV_BILLING_MODE", "off")
    after = pricing.load_catalog()
    run(price_book._new_provider_prices(Db(), after, [{"key": "plan:team"}]))
    monkeypatch.setenv("AV_BILLING_MODE", "sandbox")
    monkeypatch.setenv("AV_STRIPE_SECRET_KEY", "sk_test_x")
    monkeypatch.delenv("AV_PADDLE_API_KEY", raising=False)
    made = []

    async def items(db, provider, plan, price, users, percent):
        made.append((provider, plan))

    monkeypatch.setattr(service, "provider_items", items)
    run(price_book._new_provider_prices(Db(), after, [{"key": "plan:team"}, {"key": "plan:private"},
                                                      {"key": "discount:founding"}]))
    assert made == [("stripe", "team")]

    queued = []
    monkeypatch.setattr(mailer, "configured", lambda: False)
    run(price_book._notify(Db(), [row()], {"team": "c"}, after, LATER))
    monkeypatch.setattr(mailer, "configured", lambda: True)
    monkeypatch.setattr(mailer, "queue", lambda *a, **k: queued.append(a))
    monkeypatch.setattr(service, "_buyer", later((None, "en")))
    monkeypatch.setattr(price_book, "worse_for", lambda *a: False)
    run(price_book._notify(Db(), [row(plan="pro"), row()], {"team": "c"}, after, LATER))
    monkeypatch.setattr(price_book, "worse_for", lambda *a: True)
    run(price_book._notify(Db(), [row()], {"team": "c"}, after, LATER))
    assert queued == []
    assert run(price_book._driver(Db(None), row(), "a", True, LATER)) is False


def test_price_changes_are_applied_only_where_something_changed(monkeypatch):
    monkeypatch.setattr(price_book, "refresh", later())
    catalog = pricing.load_catalog()
    same = row(price={**service.figures("team", catalog)})
    other = row(plan="pro", price={**service.figures("pro", catalog)})
    assert run(price_book.apply_to_subscriptions(Db(["plan:team"], [other, same]), LATER)) == 0


def test_owner_reset_and_discount_refusals_from_the_platform(cloud, monkeypatch):  # noqa: F811
    from python.av_areas.accounts.server import platform_admin

    monkeypatch.delenv("AV_SMTP_HOST", raising=False)
    cloud.fresh()
    answer = cloud.post("/api/account/owner-reset/request", json={"email": "boss@example.org"})
    assert answer.status_code == 503
    monkeypatch.setattr(programs, "sync_discount", refusing)
    run(platform_admin._apply_discount(Db(), DEFAULT, LATER))


def test_a_provider_that_cannot_be_reached_or_answers_oddly(monkeypatch):
    def broken(request):
        raise httpx.ConnectError("no", request=request)

    monkeypatch.setattr(base, "transport", httpx.MockTransport(broken))
    with pytest.raises(base.BillingError, match="provider_unreachable"):
        run(base.request("GET", "https://api.stripe.com/v1/x"))
    assert base.from_iso(None) is None
    monkeypatch.setattr(base, "transport", httpx.MockTransport(lambda r: httpx.Response(200, json={"data": {}})))
    monkeypatch.setenv("AV_BILLING_MODE", "sandbox")
    monkeypatch.setenv("AV_PADDLE_API_KEY", "pdl_sdbx_apikey_x")
    with pytest.raises(base.BillingError, match="billing_not_configured"):
        run(paddle.create_checkout(ref="r", items=[("p", 1)], email="a@example.org", company=True,
                                   success_url="https://x", cancel_url="https://x"))


def test_changing_items_and_a_dispute_at_stripe(monkeypatch):
    state = fake.State()
    state.subscriptions["sub_1"] = [("price_old", 1), ("price_kept", 1)]
    state.charge_customers["ch_1"] = "cus_9"
    monkeypatch.setattr(base, "transport", fake.transport(state))
    monkeypatch.setenv("AV_BILLING_MODE", "sandbox")
    monkeypatch.setenv("AV_STRIPE_SECRET_KEY", "sk_test_x")
    run(stripe.change_items("sub_1", [("price_kept", 2), ("price_new", 1)], prorate=False))
    sent = state.calls[-1][2]
    assert "true" in sent.values() and "price_new" in sent.values()
    event = run(stripe.parse_event({"id": "e", "type": "charge.dispute.created", "created": NOW,
                                    "data": {"object": {"charge": "ch_1"}}}))
    assert event.kind == "refunded" and event.customer_id == "cus_9"


def test_checkout_and_end_events_and_refused_portal_calls(shop):  # noqa: F811
    tokens, ref = buy(shop)
    head = bearer(tokens)
    if shop.provider == "stripe":
        done = shop._envelope("checkout.session.completed",
                              {"client_reference_id": ref, "subscription": "sub_1", "customer": "cus_1"}, NOW + 1)
        assert shop.send(done).json() == {"result": "applied"}
    assert shop.send({"nothing": "here"}).status_code == 400
    shop.state.fail = True
    for path in ("/api/billing/portal", "/api/billing/cancel"):
        shop.app.fresh()
        assert shop.app.post(path, headers=head).status_code == 502
    shop.state.fail = False
    ended = shop.subscription(ref, shop.items(), status="canceled", when=NOW + 5)
    assert shop.send(ended).json() == {"result": "applied"}
    assert sql("SELECT status FROM subscriptions WHERE id = '%s'" % ref)[0][0] == "canceled"


def test_the_last_billing_refusals(monkeypatch):
    from fastapi import HTTPException

    from python.av_areas.accounts.server import platform_admin
    from python.av_areas.accounts.server import accounts
    from python.av_areas.accounts.server.billing import routes

    request = SimpleNamespace(state=SimpleNamespace(scopes=["read"]))
    with pytest.raises(HTTPException):
        routes._require_admin(request)
    monkeypatch.setenv("AV_BILLING_MODE", "sandbox")
    monkeypatch.setattr(service, "current_subscription", later(row(status="past_due")))
    assert run(programs.sync_discount(Db(), DEFAULT, datetime(2026, 12, 1))) is False
    referral = SimpleNamespace(id="r", referrer_account_id="a", friend_account_id="b", referrer_applied_at=None,
                               friend_applied_at=datetime(2026, 12, 1))
    assert run(programs.apply_free_months(Db([referral], row(), ("busy",)), datetime(2026, 12, 1))) == 0

    monkeypatch.setattr(price_book, "refresh", later())
    monkeypatch.setattr(price_book, "_subscriptions", later([row(plan="pro")]))
    monkeypatch.setattr(price_book, "apply_to", lambda catalog, changes: catalog)
    assert run(price_book.preview(Db(), [{"key": "plan:team"}]))["affected_customers"] == 0

    account = SimpleNamespace(id="a", email="a@example.org")
    monkeypatch.setattr(programs, "_signed_in_admin", lambda request, who: (account, DEFAULT))
    monkeypatch.setattr(programs, "fits", later(False))
    monkeypatch.setattr(accounts, "_body", later({"program": "startup", "workspace": DEFAULT}))
    with pytest.raises(HTTPException) as refused:
        run(programs.apply_for_program(request, who=(account, None), db=Db(None)))
    assert refused.value.detail["error"] == "too_many_users"
    monkeypatch.setattr(platform_admin, "_tenant", later(SimpleNamespace(id=DEFAULT)))
    with pytest.raises(HTTPException) as refused:
        run(platform_admin.add_discount(request, db=Db()))
    assert refused.value.detail["error"] == "too_many_users"


def test_the_owner_key_works_even_without_a_free_seat(api, monkeypatch):  # noqa: F811
    from fastapi import HTTPException

    from python.av_core import passwords
    from python.av_areas.accounts.server import accounts
    from python.av_server import owner_tool

    async def full(*a, **k):
        raise HTTPException(status_code=403, detail="entitlement_denied")

    monkeypatch.setattr(accounts, "add_member", full)
    data = {"email": "boss@example.org", "key_hash": passwords.hash_password("Owner-Key-123456"), "machine_hash": "a" * 64}
    assert api.portal.call(owner_tool.set_owner, data)
    assert sql("SELECT platform_role FROM accounts")[0][0] == "admin"
