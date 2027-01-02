"""Changing every price with one command: the rules, the server's price book with its notice periods, and the source
checkout mode."""
import json
import re
import shutil
from decimal import Decimal
from pathlib import Path

import pytest
from click.testing import CliRunner

from test_accounts import api, bearer, deliver, inbox, sql  # noqa: F401
from test_billing import buy, checkout, shop, status  # noqa: F401
from test_owner_support import owner_login, set_owner, two_step
from test_server import client, db, server_module, tenancy_enforced  # noqa: F401
from test_trial_and_jobs import cloud, member, on_clock  # noqa: F401
from python.av_engine import fsutil  # noqa: E402
from python.av_areas.accounts.command import price as cmd_owner_price
from python.av_areas.system.service import docs_sync
from python.av_cli.main import cli  # noqa: E402
from python.av_core import pricing  # noqa: E402
from python.av_areas.accounts.server import price_book  # noqa: E402
from python.av_areas.accounts.server.billing import base  # noqa: E402
from av_areas.accounts.service import prices
from av_core import operations, price_rules

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def shipped_prices():
    pricing.set_overrides({})
    yield
    pricing.set_overrides({})


# --- rules ----------------------------------------------------------------------------------------

def test_values_are_read_in_euros_and_checked():
    catalog = pricing.shipped_catalog()
    change = price_rules.set_values(catalog, "enterprise", {"base": "549", "per_user": "32", "max_users": "none",
                                                            "overage": "0.04"})
    assert change == [{"key": "plan:enterprise", "old": {"base": 49900, "per_user": 2900, "overage_cents_per_gb": 3},
                       "new": {"base": 54900, "per_user": 3200, "overage_cents_per_gb": 4}}]
    assert price_rules.set_values(catalog, "discount:founding", {"percent": 25, "limit": 100})[0]["new"] == \
        {"percent": 25, "limit": 100}
    assert price_rules.set_values(catalog, "service:onboarding", {"base": 249})[0]["new"] == {"base": 24900}
    assert price_rules.set_values(catalog, "pro", {"base": 8}) == []
    for target, values in (("gold", {"base": 1}), ("plan:", {"base": 1}), ("x:y", {"base": 1}), ("pro", {"wings": 1}),
                           ("pro", {"base": "-1"}), ("pro", {"base": "1.234"}), ("pro", {"base": "abc"}),
                           ("pro", {"storage_gb": "1.5"}), ("discount:founding", {"percent": 101}),
                           ("discount:academic", {"limit": 5}), ("pro", {"base": "inf"})):
        with pytest.raises(price_rules.PriceError):
            price_rules.set_values(catalog, target, values)


def test_adjust_rounds_and_leaves_free_plans():
    catalog = pricing.shipped_catalog()
    changes = {c["key"]: c["new"] for c in price_rules.adjust(catalog, catalog["order"], "+10%")}
    assert "plan:private" not in changes and changes["plan:pro"] == {"base": 900}
    assert changes["plan:team"] == {"per_user": 1650} and changes["plan:enterprise"] == {"base": 54900, "per_user": 3200}
    assert price_rules.adjust(catalog, ["pro"], "+10%", exact=True)[0]["new"] == {"base": 880}
    assert price_rules.adjust(catalog, ["team"], "-2")[0]["new"] == {"per_user": 1300}
    assert price_rules.adjust(catalog, ["team"], "0") == []
    assert price_rules.rounded(Decimal("2049")) == 2000 and price_rules.rounded(Decimal("2050")) == 2100
    for by in ("-200", "-101%", "much", "nan"):
        with pytest.raises(price_rules.PriceError):
            price_rules.adjust(catalog, ["team"], by)


def test_prices_below_cost_are_called_out():
    catalog = pricing.shipped_catalog()
    assert price_rules.below_cost(catalog) == []
    cheap = price_rules.apply_to(catalog, [{"key": "plan:team", "new": {"per_user": 100}},
                                           {"key": "plan:pro", "new": {"overage_cents_per_gb": 0}},
                                           {"key": "plan:enterprise", "new": {"per_user": 10}}])
    warnings = " ".join(price_rules.below_cost(cheap))
    assert "team" in warnings and "payment fee" in warnings and "extra storage" in warnings
    assert catalog["plans"]["team"]["per_user"] == 1500  # a copy was changed


def test_overrides_reach_every_reader_of_the_catalog():
    pricing.set_overrides({"plan:pro": {"base": 1234}, "plan:gone": {"base": 1}})
    assert pricing.load_catalog()["plans"]["pro"]["base"] == 1234
    assert pricing.shipped_catalog()["plans"]["pro"]["base"] == 800


# --- the server's price book ----------------------------------------------------------------------

def admin(app):
    set_owner(app)
    two_step()
    return owner_login(app).json()


def call(app, tokens, method, path, **kwargs):
    return getattr(app, method)(f"/api/platform/{path}", headers=bearer(tokens), **kwargs)


def move(app, days):
    return on_clock(app, price_book.apply_to_subscriptions, days=days)


def monthly(shop, tokens):  # noqa: F811
    return status(shop, tokens)["subscription"]["monthly_cents"]


def test_a_change_is_shown_first_and_new_buyers_get_it_at_once(shop, inbox):  # noqa: F811
    boss = admin(shop.app)
    preview = call(shop.app, boss, "post", "prices/preview", json={"set": "team", "values": {"per_user": 20}}).json()
    assert preview["changes"][0]["new"] == {"per_user": 2000} and preview["affected_customers"] == 0
    assert shop.app.get("/api/pricing").json()["plans"]["team"]["per_user"] == 1500
    done = call(shop.app, boss, "post", "prices", json={"set": "team", "values": {"per_user": 20}}).json()
    assert done["changed"] == 1
    assert shop.app.get("/api/pricing").json()["plans"]["team"]["per_user"] == 2000
    buyer = member(shop.app, "late@example.org")
    assert checkout(shop, buyer, users=2).json()["net_cents"] == 2 * 1400  # founding, on the new price
    assert call(shop.app, boss, "post", "prices", json={"set": "team", "values": {"per_user": 20}}).json() == \
        {"changed": 0}
    for body in ({"set": "team"}, {"adjust": []}, {"set": "nothing", "values": {"base": 1}}):
        assert call(shop.app, boss, "post", "prices", json=body).status_code == 422
    listed = call(shop.app, boss, "get", "prices").json()
    assert listed["plans"]["team"]["per_user"] == 2000 and listed["not_accepted"] == []
    history = call(shop.app, boss, "get", "prices/history").json()
    assert history[0]["new"] == {"per_user": 2000} and history[0]["undone"] is False
    assert call(shop.app, boss, "post", "prices/undo").json()["changes"][0]["new"] == {"per_user": 1500}
    assert shop.app.get("/api/pricing").json()["plans"]["team"]["per_user"] == 1500
    assert sql("SELECT count(*) FROM price_book WHERE key = 'plan:team'")[0][0] == 0
    assert call(shop.app, boss, "post", "prices/undo").status_code == 404
    assert call(shop.app, boss, "get", "prices/history").json()[0]["undone"] is True


def test_companies_pay_more_after_thirty_days_and_less_at_renewal(shop, inbox):  # noqa: F811
    boss = admin(shop.app)
    company, _ = buy(shop, "company@example.org")
    before = monthly(shop, company)
    done = call(shop.app, boss, "post", "prices", json={"adjust": ["team"], "by": "+2"})
    assert done.status_code == 200, done.text
    deliver(shop.app)
    mails = [m for a, m in inbox.messages if a == "company@example.org" and "changes" in m]
    assert mails and "21.00" in mails[-1].replace("=\r\n", "")
    assert move(shop.app, 1) == 0 and monthly(shop, company) == before
    preview = call(shop.app, boss, "post", "prices/preview", json={"adjust": ["team"], "by": "+2"}).json()
    assert preview["affected_customers"] == 1 and preview["monthly_difference_cents"] > 0
    assert move(shop.app, 30) == 1 and monthly(shop, company) == 2 * 1190
    assert move(shop.app, 30) == 0
    assert call(shop.app, boss, "post", "prices", json={"set": "team", "values": {"per_user": 10}}).status_code == 200
    assert move(shop.app, 30) == 1 and monthly(shop, company) == 2 * 700


def test_private_people_keep_their_price_until_they_accept(shop, inbox):  # noqa: F811
    boss = admin(shop.app)
    person, _ = buy(shop, "private@example.org", buyer="private", company=None, withdrawal_consent=True)
    before = monthly(shop, person)
    call(shop.app, boss, "post", "prices", json={"set": "team", "values": {"per_user": 17}})
    assert move(shop.app, 30) == 0 and monthly(shop, person) == before
    assert call(shop.app, boss, "get", "prices").json()["not_accepted"][0]["plan"] == "team"
    deliver(shop.app)
    body = [m for a, m in inbox.messages if a == "private@example.org"][-1].replace("=\r\n", "").replace("=3D", "=")
    token = re.search(r"purpose=price_accept&token=([A-Za-z0-9_\-%]+)", body).group(1)
    assert "Accept the new price" in shop.app.get(f"/api/account/confirm?purpose=price_accept&token={token}").text
    shop.app.fresh()
    assert "Done" in shop.app.post("/api/account/confirm", data={"purpose": "price_accept", "token": token}).text
    assert call(shop.app, boss, "get", "prices/history").json()[0]["accepted"] == 1
    assert move(shop.app, 30) == 1 and monthly(shop, person) == 2 * 1190


def test_a_lower_limit_waits_like_a_higher_price():
    old = {"base": 0, "per_user": 1500, "included_users": 0, "storage_gb": 0, "storage_per_user_gb": 250,
           "overage_cents_per_gb": 3}
    assert price_book.worse_for(old, {**old, "storage_per_user_gb": 100}, 2, 0)
    assert price_book.worse_for(old, {**old, "overage_cents_per_gb": 4}, 2, 0)
    assert price_book.worse_for(old, {**old, "included_users": None}, 2, 0) is False
    assert price_book.worse_for(old, {**old, "per_user": 1000, "storage_per_user_gb": 300}, 2, 0) is False


def test_one_provider_refusing_changes_nothing(shop, monkeypatch):  # noqa: F811
    boss = admin(shop.app)

    async def refuse(*args, **kwargs):
        raise base.BillingError("provider_error", 502)

    monkeypatch.setattr(price_book.service, "provider_items", refuse)
    answer = call(shop.app, boss, "post", "prices", json={"set": "team", "values": {"per_user": 25}})
    assert answer.status_code == 502 and answer.json()["detail"]["error"] == "provider_refused"
    assert shop.app.get("/api/pricing").json()["plans"]["team"]["per_user"] == 1500
    assert sql("SELECT count(*) FROM price_changes")[0][0] == 0


def test_developers_see_prices_and_cannot_change_them(cloud, inbox):  # noqa: F811
    from test_owner_support import staff_tokens

    _, developer, customer = staff_tokens(cloud, inbox)
    body = {"set": "pro", "values": {"base": 9}}
    assert call(cloud, developer, "get", "prices").status_code == 200
    assert call(cloud, developer, "get", "prices/history").status_code == 200
    for path in ("prices", "prices/preview", "prices/undo"):
        assert call(cloud, developer, "post", path, json=body).status_code == 403
    assert call(cloud, customer, "get", "prices").status_code == 403


# --- the command line -----------------------------------------------------------------------------

@pytest.fixture
def checkout_copy(tmp_path, monkeypatch):
    """A tiny source checkout holding only plans.json."""
    target = tmp_path / "repo" / "python" / "av_core"
    target.mkdir(parents=True)
    shutil.copy(ROOT / "python" / "av_core" / "plans.json", target / "plans.json")
    root = tmp_path / "repo"
    monkeypatch.setattr(docs_sync, "find_root", lambda *a, **k: root)
    monkeypatch.setattr(docs_sync, "sync", lambda root, write=True: {"changed": ["README.md"], "stale": []})
    monkeypatch.setattr(fsutil, "USER_CONFIG_DIR", tmp_path / "home")
    return root


def av(*args, code=0):
    result = CliRunner().invoke(cli, ["--output", "json", "owner", "price", *args])
    assert result.exit_code == code, (args, result.exit_code, result.output)
    return json.loads(result.output.strip().splitlines()[-1])


def plans(root):
    return pricing.shipped_catalog(root / "python" / "av_core" / "plans.json")


def test_before_the_launch_the_command_edits_the_checkout(checkout_copy):
    text = (checkout_copy / "python" / "av_core" / "plans.json").read_text(encoding="utf-8")
    assert av("list")["data"]["plans"]["pro"]["base"] == 800
    assert av("history")["data"]["changes"] == []
    av("set", "enterprise", "--base=549", "--per-user=32", "--dry-run")
    assert plans(checkout_copy)["plans"]["enterprise"]["base"] == 49900
    av("set", "enterprise", "--base=549", code=15)  # no --yes, nothing to ask
    av("set", "enterprise", code=15)
    av("set", "enterprise", "--base=x", "--yes", code=15)
    done = av("set", "enterprise", "--base=549", "--per-user=32", "--yes")["data"]
    assert done["applied"] and done["docs_refreshed"] == 1
    new = plans(checkout_copy)
    assert new["plans"]["enterprise"]["base"] == 54900 and new["plans"]["enterprise"]["per_user"] == 3200
    changed = (checkout_copy / "python" / "av_core" / "plans.json").read_text(encoding="utf-8")
    assert changed.count("\n") == text.count("\n")  # only the numbers moved
    assert av("set", "enterprise", "--base=549", "--yes")["data"]["applied"] is False
    av("set", "discount:founding", "--percent=25", "--limit=100", "--yes")
    av("set", "service:onboarding", "--base=249", "--yes")
    assert plans(checkout_copy)["services"]["onboarding"]["base"] == 24900
    av("adjust", "--all", "--by=+10%", "--yes")
    assert plans(checkout_copy)["plans"]["pro"]["base"] == 900
    av("adjust", "--plan", "team", "--by=-2", "--yes")
    av("adjust", "--by=1", code=15)
    assert len(av("history")["data"]["changes"]) >= 6
    for _ in range(5):
        av("undo")
    av("undo", code=15)
    assert (checkout_copy / "python" / "av_core" / "plans.json").read_text(encoding="utf-8") == text


def test_the_command_asks_and_prints_for_people(checkout_copy, monkeypatch):
    runner = CliRunner()
    monkeypatch.setattr(cmd_owner_price.sys, "stdin", type("T", (), {"isatty": lambda self: True})())
    shown = runner.invoke(cli, ["owner", "price", "set", "pro", "--base=1", "--yes"])
    assert shown.exit_code == 0, shown.output
    assert "EUR 8.00 -> EUR 1.00" in shown.output and "below cost" in shown.output
    assert "plan:pro" in runner.invoke(cli, ["owner", "price", "history"]).output
    listing = runner.invoke(cli, ["owner", "price", "list"]).output
    assert "service:workshop" in listing and "discount:founding" in listing
    runner.invoke(cli, ["owner", "price", "undo"])
    assert "No price was changed" in runner.invoke(cli, ["owner", "price", "history"]).output


def test_a_live_cloud_or_server_flag_uses_the_server(checkout_copy, monkeypatch):
    (checkout_copy / "website").mkdir()
    config = checkout_copy / "website" / "site.config.json"
    config.write_text('{"cloud_live": false}', encoding="utf-8")
    looking = operations.Context(extra={"checkout": cmd_owner_price._checkout})
    assert prices.source(looking, False) == checkout_copy and prices.source(looking, True) is None
    config.write_text('{"cloud_live": true}', encoding="utf-8")
    assert prices.source(looking, False) is None

    calls = []
    answers = {"/api/platform/prices/preview": {"changes": [{"key": "plan:pro", "old": {"base": 800}, "new": {"base": 900}}],
                                                "currency": "EUR", "warnings": [], "affected_customers": 1,
                                                "monthly_difference_cents": 100},
               "/api/platform/prices": {"effective_at": "2027-01-01T00:00:00"},
               "/api/platform/prices/history": [{"key": "plan:pro", "old": {}, "new": {}, "undone": True,
                                                 "created_at": "2026-12-01T00:00:00"}],
               "/api/platform/prices/undo": {"changes": []}}

    def server(command, method, path, body=None):
        calls.append((method, path))
        if path == "/api/platform/prices" and method == "GET":
            return {**pricing.shipped_catalog(), "not_accepted": []}
        return answers[path]

    monkeypatch.setattr(prices, "server_call", server)
    assert av("set", "pro", "--base=9", "--yes")["data"]["applied"] is True
    assert av("list")["data"]["not_accepted"] == []
    assert av("history")["data"]["changes"][0]["undone"] is True
    av("undo")
    assert "(undone)" in CliRunner().invoke(cli, ["owner", "price", "history"]).output
    assert ("POST", "/api/platform/prices/undo") in calls


def test_the_text_editor_refuses_what_it_cannot_change(monkeypatch):
    text = '{"plans": {"pro": {"title": "Pro", "base": 800}}}'
    with pytest.raises(price_rules.PriceError):
        prices.edit_catalog_text(text, [{"key": "plan:pro", "new": {"per_user": 1}}])
    with pytest.raises(price_rules.PriceError):
        prices.edit_catalog_text('{"plans": {"pro": {"base": 1', [{"key": "plan:pro", "new": {"base": 2}}])
    monkeypatch.chdir(ROOT)  # it looks up from the current folder, which an earlier test may have left
    assert cmd_owner_price._checkout() is not None
