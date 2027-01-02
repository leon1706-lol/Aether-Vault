"""Exact borders in the paths that decide who pays, who may write and what gets deleted: licenses, trials, the billing
service and accounts. Each case here fails when one comparison or number in those modules is changed."""
# ruff: noqa: F811 -- pytest fixtures imported from other test modules
import asyncio
import uuid
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from test_accounts import api, inbox, sql  # noqa: F401
from test_server import client, db, server_module, tenancy_enforced  # noqa: F401
from test_trial_and_jobs import cloud, member, on_clock  # noqa: F401
from python.av_areas.accounts.server import licenses
from python.av_areas.accounts.server import trials
from python.av_areas.accounts.server import accounts
from python.av_server import plan_state
from python.av_areas.accounts.server.billing import base, service

NOW = datetime(2026, 6, 1, 12, 0, 0)


def run(coroutine):
    return asyncio.run(coroutine)


def later(value=None):
    async def call(*a, **k):
        return value

    return call


class Result:
    def __init__(self, value):
        self.value = value

    def scalar_one_or_none(self):
        return self.value

    scalar = scalar_one = first = scalar_one_or_none

    def scalars(self):
        return self

    def all(self):
        return self.value or []

    def __iter__(self):
        return iter(self.value or [])


class Db:
    """Answers `execute` from a list, in order, and remembers what was added."""

    def __init__(self, *answers, rows=None):
        self.answers, self.rows, self.added = list(answers), rows or {}, []
        self.info = {}

    async def execute(self, *a, **k):
        return Result(self.answers.pop(0) if self.answers else None)

    async def get(self, model, key, **k):
        return self.rows.get(model.__name__)

    def add(self, row):
        self.added.append(row)

    async def flush(self):
        pass

    async def commit(self):
        pass


def request(scopes=(), headers=None, principal=None):
    return SimpleNamespace(state=SimpleNamespace(scopes=list(scopes), principal=principal), headers=headers or {},
                           client=None)


def refusal(function, *args):
    try:
        result = function(*args)
        if asyncio.iscoroutine(result):
            run(result)
    except Exception as exc:
        return getattr(exc, "status_code", None) or getattr(exc, "status", None)
    return None


TENANT_TABLES = ("role_bindings", "users", "discount_slots", "subscriptions", "workspace_invites", "trials",
                 "tenant_usage")


@pytest.fixture
def tenant(db):
    """Extra workspaces, removed again: the server tests' cleanup keeps the tenants table."""
    made = []

    def make(prefix):
        name = f"{prefix}-{uuid.uuid4().hex[:8]}"
        sql("INSERT INTO tenants (id, slug, name, status, settings, created_at) VALUES"
            f" ('{name}', '{name}', '{name}', 'active', '{{}}', now())")
        made.append(name)
        return name

    yield make
    for name in made:
        for table in TENANT_TABLES:
            sql(f"DELETE FROM {table} WHERE {'workspace_id' if table in ('discount_slots', 'trials') else 'tenant_id'} = '{name}'")
        sql(f"DELETE FROM tenants WHERE id = '{name}'")


def account():
    sql("INSERT INTO accounts (id, locale, created_at, updated_at) VALUES ('a', 'en', now(), now())")


# --- licenses ----------------------------------------------------------------------------------------

def test_only_a_workspace_admin_with_a_bearer_account_is_checked():
    assert refusal(licenses._workspace, request(["read"])) == 403

    class Untouched:
        async def execute(self, *a):
            raise AssertionError("another kind of credential is not an account")

    run(licenses._require_verified_account(request(headers={"authorization": "Basic abc"}), Untouched()))


# --- trials ------------------------------------------------------------------------------------------

def test_the_documented_retention_numbers():
    assert trials.PURGE_WARNINGS == (30, 7, 1)
    assert trials.DEVICE_HASH_DAYS == 730  # "device hashes are deleted after 24 months"


def test_a_lapse_is_dated_from_the_end_of_grace(monkeypatch):
    def since(*sources):
        monkeypatch.setattr(plan_state, "sources_of", later((list(sources), {})))
        return run(trials._lapsed_since(Db(), "t", NOW))

    Source = trials.plan_rules.Source
    old = NOW - timedelta(days=400)
    assert since(Source("license", "enterprise", ends_at=old)) == old + timedelta(days=14)
    assert since(Source("subscription", "pro", failed_at=old)) == old + timedelta(days=7)
    assert since(Source("subscription", "pro", ends_at=old)) == old
    assert since(Source("license", "enterprise", ends_at=NOW + timedelta(days=1))) is None
    assert since() is None


def test_the_data_is_deleted_only_after_three_warnings_and_their_time(monkeypatch):
    sent, gone = [], []

    async def mail(db, tenant_id, template, **values):
        sent.append(values["date"])

    async def delete(db, tenant_id, folder):
        gone.append(tenant_id)

    monkeypatch.setattr(trials, "_mail_owners", mail)
    monkeypatch.setattr(trials, "delete_workspace_data", delete)
    monkeypatch.setattr(trials.edition, "is_cloud", lambda: True)
    tenant = SimpleNamespace(id="t", settings={})

    def day(days_left, warned=None, not_before=None):
        since = NOW + timedelta(days=days_left) - timedelta(days=90)
        monkeypatch.setattr(trials, "_lapsed_since", later(since))
        if warned is not None:
            tenant.settings = {"purge": {"warned": warned, "not_before": not_before or ""}}
        return run(trials.expire_cloud_data(Db([tenant]), None, NOW))

    day(31)
    assert sent == []
    day(30)
    assert len(sent) == 1 and tenant.settings["purge"]["warned"] == [30]
    day(30)
    assert len(sent) == 1  # once each
    assert day(-1, warned=[30, 7, 1], not_before=(NOW + timedelta(seconds=1)).isoformat()) == []
    assert day(1, warned=[30, 7, 1], not_before=NOW.isoformat()) == []  # not yet due
    assert day(0, warned=[30, 7, 1], not_before=NOW.isoformat()) == ["t"] and gone == ["t"]


def test_deleting_a_workspace_leaves_the_others_usage(db, tenant):
    kept = tenant("kept")
    sql(f"INSERT INTO tenant_usage (tenant_id, bytes) VALUES ('{kept}', 5)")
    on_clock(db, lambda s, now: trials.delete_workspace_data(s, "gone", None))
    assert sql(f"SELECT bytes FROM tenant_usage WHERE tenant_id = '{kept}'")[0][0] == 5


def test_reminders_and_states_use_the_given_time(db, tenant, monkeypatch):
    place = tenant("trial")
    account()
    sql("INSERT INTO trials (id, account_id, workspace_id, started_at, ends_at, reminded) VALUES ('t1', 'a',"
        f" '{place}', now() - interval '14 days', now(), '[]')")
    ends = sql("SELECT ends_at FROM trials")[0][0]
    assert on_clock(db, lambda s, now: trials.remind(s, ends)) == 0  # ended trials are not reminded
    seen = []

    async def apply(db_, tenant_id, now):
        seen.append(now)

    monkeypatch.setattr(plan_state, "apply", apply)
    given = datetime(2030, 1, 1)
    on_clock(db, lambda s, now: trials.refresh_states(s, given))
    assert seen == [given]


def test_old_device_hashes_go_and_newer_ones_stay(db):
    account()
    for name, age in (("old", 731), ("new", 729)):
        sql("INSERT INTO devices (id, account_id, machine_hash, first_seen_at, last_seen_at) VALUES"
            f" ('{name}', 'a', 'h', now() - interval '900 days', now() - interval '{age} days')")
    on_clock(db, lambda s, now: trials.forget_old_devices(s))
    assert [row[0] for row in sql("SELECT id FROM devices WHERE machine_hash IS NOT NULL")] == ["new"]


def test_a_device_seen_exactly_at_the_limit_is_still_kept(db):
    account()
    for name, seen in (("limit", NOW - timedelta(days=trials.DEVICE_HASH_DAYS)),
                       ("past", NOW - timedelta(days=trials.DEVICE_HASH_DAYS, seconds=1))):
        sql("INSERT INTO devices (id, account_id, machine_hash, first_seen_at, last_seen_at) VALUES"
            f" ('{name}', 'a', 'h', '{seen}', '{seen}')")
    on_clock(db, lambda s, _now: trials.forget_old_devices(s, NOW))
    assert [row[0] for row in sql("SELECT id FROM devices WHERE machine_hash IS NOT NULL")] == ["limit"]


def test_only_an_admin_may_end_a_trial_of_the_workspace():
    assert refusal(trials._owns, request(["read"]), None) == 403
    assert refusal(trials._owns, request(["admin"]), None) is None and refusal(trials._owns, request(["*"]), None) is None


def test_a_member_is_named_after_the_user_name_before_the_address():
    for username, email, name in (("mia", "other@x.org", "mia"), (None, "ann.b@x.org", "ann.b"), (None, None, "user")):
        assert accounts._username_for(SimpleNamespace(username=username, email=email)) == name


def test_days_left_round_up_and_stop_at_zero(monkeypatch):
    who = (None, SimpleNamespace(tenant_id="t"))
    monkeypatch.setattr(plan_state, "compute", later(None))

    def status(delta):
        trial = SimpleNamespace(ends_at=trials.utcnow_naive() + delta)
        return run(trials.trial_status(who, Db(trial)))

    assert status(timedelta(days=200, seconds=100))["days_left"] == 201
    assert status(timedelta(days=-3))["days_left"] == 0
    assert status(timedelta(days=1))["read_only"] is False


def test_two_unrelated_people_each_get_a_trial(cloud):
    from test_accounts import bearer

    for email, letter in (("one@example.org", "a"), ("two@example.org", "c")):
        tokens = member(cloud, email)
        hashes = {"machine_hash": letter * 64, "mac_hash": chr(ord(letter) + 1) * 64}
        assert cloud.post("/api/account/trial", json=hashes, headers=bearer(tokens)).status_code == 200


# --- billing -----------------------------------------------------------------------------------------

def test_users_must_be_a_positive_number():
    catalog = {"plans": {"team": {"max_users": 5, "included_users": 0}}}
    with pytest.raises(base.BillingError) as error:
        service.check_users("team", 0, 0, catalog)
    assert error.value.status == 422


def test_the_founding_discount_only_when_it_is_the_larger_one(monkeypatch):
    asked = []

    async def reserve(*a):
        asked.append(a)
        return True

    monkeypatch.setattr(service, "_reserve_founding", reserve)
    assert run(service.discount_percent(Db([(50, "academic")]), "t", "team", NOW)) == 50 and not asked
    assert run(service.discount_percent(Db([]), "t", "enterprise_plus", NOW)) == 0 and not asked
    assert run(service.discount_percent(Db([]), "t", "pro", NOW)) == 30 and len(asked) == 1


def test_a_founding_place_is_held_for_a_day(db, tenant):
    one, two = tenant("one"), tenant("two")
    def reserve(tenant, at):
        return on_clock(db, lambda s, now: service._reserve_founding(s, tenant, 1, at))

    start = datetime(2026, 6, 1)
    assert reserve(one, start) is True
    assert reserve(two, start + service.RESERVATION) is False
    assert reserve(two, start + service.RESERVATION + timedelta(seconds=1)) is True


def subscription(**values):
    row = SimpleNamespace(id="r", tenant_id="t", provider="stripe", status="active", plan="team", users=2,
                          price={}, discount_percent=0, provider_subscription_id="sub", provider_customer_id="c",
                          last_event_at=None, period_start=None, period_end=None, ends_at=None, failed_at=None,
                          max_users=None, storage_cap_cents=None)
    row.__dict__.update(values)
    return row


def apply(monkeypatch, row, kind, **values):
    activated = []
    monkeypatch.setattr(service, "_row_for", later(row))
    monkeypatch.setattr(service, "_meaning", later(None))
    monkeypatch.setattr(plan_state, "apply", later())
    monkeypatch.setattr(service.plan_state, "apply", later())

    async def note(*a):
        activated.append(1)

    monkeypatch.setattr(service, "_activated", note)
    event = base.Event(event_id="e", kind=kind, occurred_at=NOW, **values)
    assert run(service.apply_event(Db((1,)), "stripe", event)) == "applied"
    return activated


def test_what_a_notification_keeps_and_changes(monkeypatch):
    before = datetime(2026, 1, 1)
    row = subscription(period_start=before, period_end=before)
    assert apply(monkeypatch, row, "subscription", status="active") == []  # it was active already
    assert row.period_start == before and row.period_end == before
    pending = subscription(status="pending")
    assert apply(monkeypatch, pending, "subscription", status="active") == [1]
    ended = subscription(ends_at=before)
    apply(monkeypatch, ended, "ended")
    assert ended.ends_at == before
    at_once = subscription(ends_at=NOW)
    apply(monkeypatch, at_once, "ended")
    assert at_once.ends_at == NOW
    ahead = subscription(ends_at=NOW + timedelta(days=9))
    apply(monkeypatch, ahead, "ended")
    assert ahead.ends_at == NOW


def test_a_place_is_confirmed_only_for_a_discounted_purchase(monkeypatch):
    monkeypatch.setattr(service, "_buyer", later((None, "en")))
    slot = SimpleNamespace(confirmed_at=None)
    run(service._activated(Db(slot), subscription(discount_percent=0), NOW))
    assert slot.confirmed_at is None
    run(service._activated(Db(None), subscription(discount_percent=30), NOW))
    run(service._activated(Db(slot), subscription(discount_percent=30), NOW))
    assert slot.confirmed_at == NOW


def test_an_upgrade_is_charged_at_once(monkeypatch):
    calls = []

    class Provider:
        async def change_items(self, subscription_id, items, prorate):
            calls.append(prorate)

    monkeypatch.setattr(service, "adapter", lambda name: Provider())
    monkeypatch.setattr(service, "provider_items", later([]))
    catalog = service.pricing.load_catalog()
    row = subscription(price=service.figures("team", catalog), period_end=NOW)
    assert run(service.change(Db(), row, "team", 4)) == "now" and calls == [True]
    seat = subscription(plan="enterprise", users=10, max_users=12, price=service.figures("enterprise", catalog))
    monkeypatch.setattr(service, "current_subscription", later(seat))
    monkeypatch.setattr(service.plan_state, "apply", later())
    for have, users, maximum, grows in ((9, 10, 12, False), (10, 10, 12, True), (12, 12, 12, False)):
        seat.users, seat.max_users = users, maximum
        monkeypatch.setattr(service, "members", later(have))
        assert run(service.grow_for_new_member(Db(), "t")) is grows, (have, users)
    assert calls == [True, True]


def test_extra_storage_is_what_goes_past_the_included_amount(monkeypatch):
    monkeypatch.setattr(service.usage, "average_gb", later(1000))
    row = subscription(users=2, period_start=NOW, storage_cap_cents=10_000,
                       price={"storage_gb": 100, "storage_per_user_gb": 250, "overage_cents_per_gb": 3})
    assert run(service.extra_storage_cents(Db(), row, NOW.date())) == (1200, 400)


def test_usage_is_billed_in_the_last_day_and_a_half(db, tenant, monkeypatch):
    asked = []

    async def cents(*a):
        asked.append(1)
        return 0, 0

    monkeypatch.setattr(service, "extra_storage_cents", cents)
    place = tenant("bill")
    sql("INSERT INTO subscriptions (id, tenant_id, provider, plan, status, users, price, discount_percent,"
        " storage_cap_cents, period_start, period_end, created_at) VALUES ('s', '" + place + "', 'stripe', 'team', 'active', 2,"
        " '{}', 0, 100, '2026-05-01', '2026-06-01 12:00:00', now())")
    end = datetime(2026, 6, 1, 12)
    on_clock(db, lambda s, now: service.report_usage(s, end - timedelta(hours=36)))
    on_clock(db, lambda s, now: service.report_usage(s, end - timedelta(hours=36, seconds=1)))
    assert asked == [1]


def test_storage_warnings_start_at_80_and_100_percent(monkeypatch):
    queued = []
    monkeypatch.setattr(service.mailer, "queue", lambda *a, **k: queued.append(k["percent"]))
    monkeypatch.setattr(service, "_buyer", later((SimpleNamespace(email="a@example.org"), "en")))
    monkeypatch.setattr(service.plan_state, "compute", later(SimpleNamespace(storage_limit=100)))
    for stored in (79, 80, 99, 100):
        monkeypatch.setattr(service.usage, "used", later(stored))
        row = subscription(price={}, period_start=NOW)
        run(service.warn_storage(Db([row], rows={"DBTenant": SimpleNamespace(name="w")}), NOW))
    assert queued == ["80", "80", "100"]


# --- accounts ----------------------------------------------------------------------------------------

def test_a_taken_address_is_not_copied_to_a_new_member(monkeypatch):
    monkeypatch.setattr(accounts.entitlements, "require_seat", later())
    account = SimpleNamespace(id="a", username="ann", email="ann@example.org", display_name="Ann")
    for others, email in ((1, None), (0, "ann@example.org")):
        session = Db(None, None, 0, others)
        user = run(accounts.add_member(session, account, "t", "maintainer"))
        assert user.email == email


def test_a_session_keeps_the_browser_name():
    session = Db()
    accounts._add_session(session, SimpleNamespace(id="u", tenant_id="t"), "a",
                          request(headers={"user-agent": "curl/8"}))
    assert session.added[0].user_agent == "curl/8"


def test_staff_cannot_drop_two_step_and_an_invite_count_is_limited(monkeypatch):
    monkeypatch.setattr(accounts.base, "_body", later({"password": "x"}))
    monkeypatch.setattr(accounts.base, "_throttle", lambda *a: None)
    monkeypatch.setattr(accounts.edition, "is_cloud", lambda: True)
    who = (SimpleNamespace(id="a", platform_role="admin", password_hash=None), SimpleNamespace(tenant_id="t"))
    assert refusal(accounts.totp_disable, request(), who, Db()) == 403
    monkeypatch.setattr(accounts.base, "_body", later({"max_uses": 101}))
    monkeypatch.setattr(accounts.teams, "_may_manage_users", lambda *a: ["*"])
    monkeypatch.setattr(accounts.authz, "can_grant", lambda *a: True)
    assert refusal(accounts.create_invite, request(), who, Db([])) == 422


def test_only_usable_invites_are_listed(db, tenant, monkeypatch):
    monkeypatch.setattr(accounts.teams, "_may_manage_users", lambda *a: ["*"])
    place = tenant("invite")
    account()
    for name, uses, hours in (("open", 0, 1), ("used", 2, 1), ("old", 0, -1)):
        sql("INSERT INTO workspace_invites (id, tenant_id, code_hash, role, max_uses, uses, expires_at, created_at,"
            f" created_by) VALUES ('{name}', '{place}', '{name}', 'reader', 2, {uses}, now() + interval '{hours} hours',"
            " now(), 'a')")
    who = (None, SimpleNamespace(tenant_id=place))
    listed = on_clock(db, lambda s, now: accounts.list_invites(request(), who, s), commit=False)
    assert [row["id"] for row in listed] == ["open"]


def test_a_switched_off_sign_in_method_and_a_deletion_without_an_address(monkeypatch):
    off = SimpleNamespace(enabled=False)
    monkeypatch.setitem(accounts.oauth_login.PROVIDERS, "off", off)
    assert refusal(accounts._provider, "off") == 404
    queued = []
    monkeypatch.setattr(accounts.mailer, "queue", lambda *a, **k: queued.append(a))
    monkeypatch.setattr(accounts.mailer, "configured", lambda: True)
    monkeypatch.setattr(accounts.base, "_body", later({}))
    monkeypatch.setattr(accounts.base, "_throttle", lambda *a: None)
    monkeypatch.setattr(accounts.data, "_sole_owned", later([]))
    monkeypatch.setattr(accounts.base, "_end_sessions", later())
    account = SimpleNamespace(id="a", email=None, password_hash=None, locale="en", deletion_requested_at=None)
    run(accounts.request_deletion(request(), (account, SimpleNamespace(tenant_id="t")), Db()))
    assert queued == []


def test_a_workspace_with_a_plan_gets_no_trial(monkeypatch):
    who = SimpleNamespace(id="a", email_verified_at=NOW)
    monkeypatch.setattr(plan_state, "sources_of", later((["plan"], {})))
    assert refusal(trials.start, Db(None, None), who, "t", "a" * 64, "b" * 64, NOW) == 409


def test_more_users_on_the_same_plan_keep_the_agreed_price(monkeypatch):
    seen = []

    async def items(db_, provider, plan, price, users, percent):
        seen.append(price["per_user"])
        return []

    monkeypatch.setattr(service, "provider_items", items)
    monkeypatch.setattr(service, "adapter", lambda name: SimpleNamespace(change_items=later()))
    agreed = {**service.figures("team", service.pricing.load_catalog()), "per_user": 900}
    run(service.change(Db(), subscription(price=agreed, period_end=NOW), "team", 4))
    assert seen == [900]


def test_signing_in_to_a_second_workspace_needs_membership(monkeypatch):
    first, second = SimpleNamespace(tenant_id="one"), SimpleNamespace(tenant_id="two")
    who = SimpleNamespace(id="a", suspended_at=None)
    monkeypatch.setattr(accounts.base, "ensure_workspace", later((first, None)))
    monkeypatch.setattr(accounts.base, "memberships", later([(second, None)]))
    monkeypatch.setattr(accounts.base, "_add_session", lambda db_, user, *a: user.tenant_id)
    assert run(accounts.sign_in(Db(), who, request(), "two")) == "two"
    assert refusal(accounts.sign_in, Db(), who, request(), "three") == 404


def test_a_new_member_gets_the_address_unless_someone_here_has_it(db, tenant, monkeypatch):
    monkeypatch.setattr(accounts.entitlements, "require_seat", later())
    account()
    for taken, expected in ((False, "ann@example.org"), (True, None)):
        place = tenant("members")
        other = "ann@example.org" if taken else "bob@example.org"
        sql("INSERT INTO users (id, tenant_id, username, email, status, source, created_at) VALUES"
            f" ('u-{place}', '{place}', 'bob', '{other}', 'active', 'local', now())")
        someone = SimpleNamespace(id="a", username="ann", email="ann@example.org", display_name="Ann")

        async def join(session, now, someone=someone, place=place):
            return (await accounts.add_member(session, someone, place, "maintainer")).email

        assert on_clock(db, join, commit=False) == expected


def join(db, place, who, role="maintainer"):
    async def run(session, now):
        return (await accounts.add_member(session, who, place, role)).username

    return on_clock(db, run)


def test_a_member_name_is_numbered_only_when_this_workspace_has_it(db, tenant, monkeypatch):
    monkeypatch.setattr(accounts.entitlements, "require_seat", later())
    account()
    elsewhere, here = tenant("members"), tenant("members")
    sql("INSERT INTO users (id, tenant_id, username, status, source, created_at) VALUES"
        f" ('u-{elsewhere}', '{elsewhere}', 'ann', 'active', 'local', now())")
    ann = SimpleNamespace(id="a", username="ann", email=None, display_name=None)
    assert join(db, here, ann) == "ann"  # another workspace's "ann" is no reason to number this one


def test_joining_again_leaves_exactly_the_new_role(db, tenant, monkeypatch):
    monkeypatch.setattr(accounts.entitlements, "require_seat", later())
    account()
    place = tenant("members")
    ann = SimpleNamespace(id="a", username="ann", email=None, display_name=None)
    join(db, place, ann, "maintainer")
    sql(f"UPDATE users SET deleted_at = now(), status = 'suspended' WHERE tenant_id = '{place}'")
    join(db, place, ann, "reader")
    assert [row[0] for row in sql(f"SELECT role_id FROM role_bindings WHERE tenant_id = '{place}'")] == ["role-reader"]
