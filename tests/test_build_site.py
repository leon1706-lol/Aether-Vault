"""scripts/build_site.py: the website pages are generated from CHANGELOG, Probleme and the README benchmark table."""
from __future__ import annotations

import importlib.util
import json
import hashlib
import re
import runpy
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "build_site.py"


def _load():
    spec = importlib.util.spec_from_file_location("build_site", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


site = _load()

CHANGELOG = """# Changelog

intro

## v1.2.0 — 2026-01-02 · Phase 9
Faster things.

### Added
- **Thing**: a `new` [link](https://x.test/a?b=1&c=2) <b>.
  continued here.

### Fixed
- **Bug**: gone.

## v1.1.0 — 2026-01-01 · Phase 8

### Changed
- **Other**: changed.
## v0.x — Phases 1-7
- stray bullet before any heading
"""

PROBLEMS = """# Problems

---

### 3. A `CI` break

**Severity:** 4/10 (red CI, no product impact) · **Status:** 🟢 `fixed`

**Problem:** broke
on two lines.
**Fix:** patched.
**Verification:** green.

---

### 2. Open one

**Severity:** 8/10 · **Status:** 🟡 `partial`

**Problem:** still **bad**.

---

### 1. Ancient

**Severity:** 1/10 · **Status:** 🔴 `closed`

---

### 0. No metadata

body only
"""

README = """x
<!-- AV:BENCH_TABLE_START -->
| # | Benchmark | vs. best competitor | Notes |
|---|---|---|---|
| 1 | Hashing | ~6.3–33x faster than Git LFS | 4 GOOD |
| 5 | Clone | ~2.4x faster than DVC | 1 GOOD |
| 7 | Storage | **63% smaller** than Git LFS | note |
| 8 | Other | Aether-only | none |
<!-- AV:BENCH_TABLE_END -->
"""


def test_inline_escapes_then_formats():
    out = site.inline("**b** `c<d>` [t](https://x/?a=1&b=2) <script>")
    assert "<strong>b</strong>" in out and "<code>c&lt;d&gt;</code>" in out
    assert 'href="https://x/?a=1&amp;b=2"' in out and "&lt;script&gt;" in out


def test_parse_changelog_reads_releases_newest_first():
    releases = site.parse_changelog(CHANGELOG)
    assert [r["version"] for r in releases] == ["v1.2.0", "v1.1.0", "v0.x"]
    first = releases[0]
    assert first["summary"] == "Faster things." and first["date"] == "2026-01-02" and first["phase"] == "Phase 9"
    assert first["sections"]["Added"][0].endswith("continued here.") and first["sections"]["Fixed"] == ["**Bug**: gone."]
    assert releases[1]["summary"] == "" and releases[1]["sections"] == {"Changed": ["**Other**: changed."]}
    assert releases[2]["date"] == "" and releases[2]["phase"] == "Phases 1-7"


def test_parse_changelog_ignores_text_before_the_first_release():
    assert site.parse_changelog("- bullet\n### Added\nplain\n") == []


def test_parse_problems_extracts_fields():
    problems = site.parse_problems(PROBLEMS)
    assert [p["number"] for p in problems] == [3, 2, 1, 0]
    assert problems[0]["problem"] == "broke on two lines." and problems[0]["fix"] == "patched."
    assert problems[1]["fix"] == "" and problems[3]["severity"] == ""


@pytest.mark.parametrize("severity,expected", [
    ("4/10 (red CI, no product impact)", "ci"), ("CI only", "ci"), ("9/10", "high"), ("5/10", "medium"), ("2/10", "low"), ("", "low")])
def test_severity_class(severity, expected):
    assert site.severity_class(severity) == expected


def test_only_fixed_and_closed_count_as_done():
    states = ("🟡 `partial`", "🔴 `closed`", "🟢 `fixed`", "", "partially fixed")
    assert [site.status_class(s) for s in states] == ["partial", "closed", "fixed", "open", "partial"]
    ordered = site.open_first(site.parse_problems(PROBLEMS))
    assert [p["number"] for p in ordered] == [2, 0, 3, 1]


def test_benchmarks_and_headline_numbers():
    rows = site.parse_benchmarks(README)
    assert [r["number"] for r in rows] == ["1", "5", "7", "8"]
    assert site.headline_numbers(rows) == {"hashing": "6.3×", "clone": "2.4×", "storage": "63%"}
    assert site.parse_benchmarks("no table") == [] and site.headline_numbers([]) == {}


def test_render_release_marks_latest_and_skips_empty_sections():
    release = site.parse_changelog(CHANGELOG)[1]
    out = site.render_release(release, latest=True)
    assert "Latest" in out and "<h4>Changed</h4>" in out and "<h4>Added</h4>" not in out and 'class="summary"' not in out
    assert "Latest" not in site.render_release(site.parse_changelog(CHANGELOG)[0], latest=False)


def test_render_problem_carries_filter_attributes():
    out = site.render_problem(site.parse_problems(PROBLEMS)[1])
    assert 'data-severity="high"' in out and 'data-status="partial"' in out and "<dt>Fix</dt>" not in out and "#2" in out


def test_project_version_is_the_newest_changelog_release(tmp_path):
    (tmp_path / "development").mkdir()
    (tmp_path / "development" / "CHANGELOG.md").write_bytes(CHANGELOG.encode())
    assert site.project_version(tmp_path) == "v1.2.0"
    (tmp_path / "development" / "CHANGELOG.md").write_bytes(b"# empty\n")
    assert site.project_version(tmp_path) == "v0.0.0"


def test_build_writes_every_page_and_asset(tmp_path):
    written = site.build(tmp_path / "out", version="v1.2.3")
    out = tmp_path / "out"
    assert {"index.html", "pricing.html", "changelog.html", "problems.html", "imprint.html", "sitemap.xml",
            "robots.txt"} <= set(written)
    index = (out / "index.html").read_text(encoding="utf-8")
    assert "v1.2.3" in index and "{{" not in index and "pip install aether-vault" in index
    assert 'class="reveal faq-title">FAQ</h2>' in index and "Questions." not in index
    assert not (out / "CNAME").exists() and (out / "assets" / "site.css").exists()
    assert (out / "assets" / "fonts" / "inter-latin-wght-normal.woff2").exists()
    changelog = (out / "changelog.html").read_text(encoding="utf-8")
    assert changelog.count('class="tag"') == 0 and "Latest" in changelog and "{{" not in changelog
    problems = (out / "problems.html").read_text(encoding="utf-8")
    assert 'data-severity="' in problems and "{{" not in problems
    assert b"\r\n" not in (out / "index.html").read_bytes()


def test_build_is_repeatable_and_replaces_stale_assets(tmp_path):
    site.build(tmp_path, version="v1")
    (tmp_path / "assets" / "stale.txt").write_bytes(b"x")
    site.build(tmp_path, version="v1")
    assert not (tmp_path / "assets" / "stale.txt").exists()


def test_build_on_a_synthetic_repo_without_numbers(tmp_path):
    root = tmp_path / "repo"
    (root / "development").mkdir(parents=True)
    (root / "website").mkdir()
    _copy_site(root)
    (root / "development" / "CHANGELOG.md").write_bytes(CHANGELOG.encode())
    (root / "development" / "Probleme.md").write_bytes(PROBLEMS.encode())
    (root / "README.md").write_bytes(b"no table")
    site.build(tmp_path / "out", root=root)
    assert "—" in (tmp_path / "out" / "index.html").read_text(encoding="utf-8")


def _copy_site(root, **config):
    shutil.copytree(ROOT / "website", root / "website", dirs_exist_ok=True)
    (root / "python" / "av_server").mkdir(parents=True)
    shutil.copy(ROOT / "python" / "av_server" / "plans.json", root / "python" / "av_server" / "plans.json")
    (root / "development").mkdir(exist_ok=True)
    (root / "development" / "CHANGELOG.md").write_bytes(CHANGELOG.encode())
    (root / "development" / "Probleme.md").write_bytes(PROBLEMS.encode())
    (root / "README.md").write_bytes(b"no table")
    path = root / "website" / "site.config.json"
    path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), **config}), encoding="utf-8")


def test_prices_come_from_the_plan_file(tmp_path):
    site.build(tmp_path, version="v1")
    text = (tmp_path / "pricing.html").read_text(encoding="utf-8")
    for expected in ("€8 plus VAT · €9.52 incl. 19% VAT (Germany)", "€15", "€499", 'from <span data-amount="299000">€2,990</span>', "Join the waitlist",
                     "Founding customers", "€990 plus VAT", 'id="calculator"', "assets/pricing.js"):
        assert expected in text, expected
    assert "{{" not in text and "mailto:" not in text
    assert site.money(150000) == "€1,500" and site.money(3) == "€0.03"
    assert "(Coming soon)" in site.feature_label("sso", {"soon": ["sso"]})
    home = (tmp_path / "index.html").read_text(encoding="utf-8")
    assert "Join the cloud waitlist" in home and ">Waitlist</a>" in home.split("</header>")[0] and "{{" not in home


def test_no_page_uses_an_id_twice(built):
    """A section named like the price data silently switched off every button and the calculator."""
    for name, page in built.items():
        ids = re.findall(r'\sid="([^"]+)"', page)
        assert sorted(ids) == sorted(set(ids)), name


def test_the_live_cloud_needs_complete_legal_pages(tmp_path):
    gaps = tmp_path / "gaps"
    _copy_site(gaps, cloud_live=True)
    with pytest.raises(ValueError, match="legal pages still have gaps"):
        site.build(tmp_path / "out", root=gaps)
    full = tmp_path / "full"
    legal = {k: "Ann & Co" for k in ("name", "address", "email", "phone", "vat_id", "hosting_provider", "mail_provider")}
    _copy_site(full, cloud_live=True, downloads_live=True, legal=legal, contact_email="hi@example.org",
               site_url="https://vault.example/")
    written = site.build(tmp_path / "live", root=full)
    assert "CNAME" in written and (tmp_path / "live" / "CNAME").read_bytes() == b"vault.example\n"
    assert "Ann &amp; Co" in (tmp_path / "live" / "imprint.html").read_text(encoding="utf-8")
    pricing = (tmp_path / "live" / "pricing.html").read_text(encoding="utf-8")
    assert "av billing upgrade team" in pricing and "Join the waitlist" not in pricing
    index = (tmp_path / "live" / "index.html").read_text(encoding="utf-8")
    assert "Pick a build" in index and "av cloud on" in index and "waitlist</a>" not in index.lower()
    _copy_site(tmp_path / "mail", contact_email="hi@example.org")
    site.build(tmp_path / "wait", root=tmp_path / "mail")
    assert "mailto:hi@example.org" in (tmp_path / "wait" / "pricing.html").read_text(encoding="utf-8")


def test_every_relative_link_points_at_a_built_file(tmp_path):
    site.build(tmp_path, version="v1")
    pages = {p.name: p.read_text(encoding="utf-8") for p in tmp_path.glob("*.html")}
    ids = {name: set(re.findall(r'\sid="([^"]+)"', text)) for name, text in pages.items()}
    for name, text in pages.items():
        for target in re.findall(r'(?:href|src)="([^"]*)"', re.sub(r"<code>.*?</code>", "", text)):
            if not target or target.startswith(("http", "mailto:", "#")):
                continue
            path, _, anchor = target.partition("#")
            if path.startswith("docs/"):
                continue  # built by mkdocs
            assert (tmp_path / path.partition("?")[0]).exists(), (name, target)
            if anchor and path in ids:
                assert anchor in ids[path], (name, target)
        assert not re.search(r'(?:href|src)="/', text), name  # the site also lives under a sub-path


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_the_browser_calculator_matches_the_server_formula():
    program = ("const p=require(process.argv[1]), plans=require(process.argv[2]), cases=require(process.argv[3]);"
               "console.log(JSON.stringify(cases.map(c=>p.invoiceLines(plans,c.plan,c.users,c.stored_gb,c.discounts,c.cap).total)))")
    paths = [ROOT / "website" / "assets" / "pricing.js", ROOT / "python" / "av_server" / "plans.json",
             ROOT / "tests" / "pricing_cases.json"]
    result = subprocess.run(["node", "-e", program, *map(str, paths)], capture_output=True, text=True, check=True)
    assert json.loads(result.stdout) == [c["total"] for c in json.loads(paths[2].read_text(encoding="utf-8"))]


def test_main_and_entry_point(tmp_path, capsys, monkeypatch):
    assert site.main(["--out", str(tmp_path / "a"), "--version", "v2"]) == 0
    assert "wrote" in capsys.readouterr().out
    monkeypatch.setattr("sys.argv", ["build_site.py", "--out", str(tmp_path / "b"), "--version", "v2"])
    with pytest.raises(SystemExit) as stop:
        runpy.run_path(str(SCRIPT), run_name="__main__")
    assert stop.value.code == 0 and (tmp_path / "b" / "index.html").exists()


def test_installing_is_offered_in_one_place_and_the_navigation(tmp_path):
    site.build(tmp_path, version="v1")
    home = (tmp_path / "index.html").read_text(encoding="utf-8")
    hero = home.split('<section class="hero">')[1].split("</section>")[0]
    assert 'class="btn' not in hero and "data-copy" not in hero
    assert home.count('id="download"') == 1 and 'href="index.html#download"' in home.split("</header>")[0]


# --- AV Lite (v1.14.0) -------------------------------------------------------------------------------------------

LITE_HEADINGS = ["What is AV Lite?", "Who is it for?", "How is it different from AV Main?", "And with AV Driver?", "One command."]


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    out = tmp_path_factory.mktemp("site")
    site.build(out, version="v1.14.0")
    return {p.name: p.read_text(encoding="utf-8") for p in out.glob("*.html")}


@pytest.mark.parametrize("live", [True, False])
def test_download_section_offers_the_three_packages_lite_first(live):
    section = site.download_section(live)
    commands = re.findall(r'data-copy="(pip install [^"]*)"', section)
    offered = [*site.INSTALL["options"], *site.INSTALL["addons"]]
    assert [c.replace("&quot;", '"') for c in commands] == [o["command"] for o in offered]
    assert section.index("Recommended") < section.index("AV Lite + AV Main")
    assert "Upgrading from 1.13 or older?" in section and "AV Main: run your own registry" in section
    assert ("releases/latest/download" in section) is live
    assert ("Desktop installers are not published yet." in section) is not live


def test_lite_page_is_a_short_overview(built):
    page = built["lite.html"]
    assert re.findall(r"<h2[^>]*>(.*?)</h2>", page) == LITE_HEADINGS
    assert 'data-copy="pip install aether-vault-lite"' in page and 'id="compare"' in page
    main = page.split("<footer>")[0]
    assert 'class="cols' not in main and "Upgrading from 1.13" not in main  # installing is the homepage's section
    assert not re.search(r"sign ?up|create an account", page, re.I)
    assert 'content="AV Lite: local-first artifact version control' in page


def test_navigation_and_footer_on_every_page(built):
    for name, page in built.items():
        nav, footer = page.split("<footer>")
        for part in (nav, footer):
            assert 'href="index.html">Home</a>' in part and 'href="lite.html">AV Lite' in part, name
            assert 'href="driver.html">AV Driver' in part, name
            assert 'href="main.html">AV Main' in part and 'href="integrations.html">Integrations' in part, name
            assert ">Features</a>" not in part, name


def test_homepage_has_the_lite_section_and_faq(built):
    page = built["index.html"]
    assert 'id="lite"' in page and page.index('id="lite"') < page.index('id="features"')
    assert "Start small. Keep everything." in page
    assert "<summary>What is AV Lite?</summary>" in page and "<summary>Lite or Main?</summary>" in page
    assert "Not with AV Lite unless you add a remote." in page
    assert "<summary>Can I use a remote?</summary>" in page
    assert "<summary>Can I move from AV Lite to AV Main later?</summary>" in page and "no usage limits" in page


def test_stylesheet_and_scripts_get_a_new_address_when_they_change(built):
    """A saved old stylesheet showed the new menu button as an empty white box."""
    for name, page in built.items():
        assert f'href="assets/site.css?v={site.asset_mark("site.css")}"' in page, name
        assert f'src="assets/site.js?v={site.asset_mark("site.js")}"' in page, name
    assert f'src="assets/pricing.js?v={site.asset_mark("pricing.js")}"' in built["pricing.html"]


def test_no_card_grid_ends_in_empty_boxes(built):
    grids = re.findall(r'<div class="grid"[^>]*>(.*?)\n  </div>', built["index.html"], re.S)
    assert len(grids) == 2 and all(g.count('class="card') % 4 == 0 for g in grids)


def test_homepage_shows_the_app_and_every_screenshot_exists(built):
    page = built["index.html"]
    images = re.findall(r'<img src="(assets/app/[^"]+)"', page)
    assert len(images) == 3 and all((ROOT / "website" / path).is_file() for path in images)
    assert re.findall(r'aria-controls="(panel-[a-z]+)"', page) == re.findall(r'<figure class="panel" id="([^"]+)"', page)


def test_icon_addresses_change_with_the_logo(built):
    mark = hashlib.sha256((ROOT / "website" / "assets" / "logo.png").read_bytes()).hexdigest()[:8]
    for name in ("favicon.ico", "favicon.svg", "apple-touch-icon.png", "logo.png"):
        assert f'assets/{name}?v={mark}"' in built["index.html"]
    mkdocs = (ROOT / "mkdocs.yml").read_text(encoding="utf-8")
    assert f"logo: assets/logo.png?v={mark}" in mkdocs and f"favicon: assets/favicon.svg?v={mark}" in mkdocs, (
        f"the logo changed: set ?v={mark} on theme.logo and theme.favicon in mkdocs.yml")


def test_edition_table_is_separate_from_plans_and_matches_editions(built):
    pricing = built["pricing.html"]
    assert pricing.index('data-tab="individual"') < pricing.index("<h2>Editions</h2>")  # prices first
    for page in (pricing, built["lite.html"]):
        table = re.search(r'<table class="bench editions">.*?</table>', page, re.S).group(0)
        rows = re.findall(r"<tr><th scope=row>(.*?)</th><td>(.*?)</td><td>(.*?)</td></tr>", table)
        assert rows == [tuple(row) for row in site.editions.EDITION_TABLE]


def test_the_product_is_only_ever_called_av_lite(built):
    for name, page in built.items():
        if name not in ("changelog.html", "problems.html"):
            assert not re.search(r"Aether Lite|Lite Edition|AV-Lite", page), name


def test_the_driver_page_and_table(built):
    page = built["driver.html"]
    assert "Your vault, as a folder." in page and "{{" not in page
    for name in ("driver.html", "lite.html", "pricing.html"):
        table = re.search(r'<table class="bench driver">.*?</table>', built[name], re.S).group(0)
        rows = re.findall(r"<tr><th scope=row>(.*?)</th><td>(.*?)</td><td>(.*?)</td><td>(.*?)</td></tr>", table)
        assert rows == [tuple(row) for row in site.editions.DRIVER_TABLE]
    assert "open source and not a separate subscription" in page and "<b>AV Driver</b> — open any version" in built["index.html"]
    assert "<b>New</b>" not in built["index.html"] and 'id="driver"' in built["index.html"]


# --- Plugin Store (v1.16.0) --------------------------------------------------------------------------------------

def test_the_store_lists_every_plugin_with_its_own_page(tmp_path):
    site.build(tmp_path, version="v1")
    entries = site.store_entries(site.ROOT)
    listing = (tmp_path / "store.html").read_text(encoding="utf-8")
    assert listing.count('<article class="plugin"') == len(entries)
    assert "Admin · Verified" in listing and 'href="store/git.html"' in listing
    for entry in entries:
        text = (tmp_path / "store" / f'{entry["id"]}.html').read_text(encoding="utf-8")
        assert "{{" not in text
        for target in re.findall(r'(?:href|src)="([^"]*)"', re.sub(r"<code>.*?</code>", "", text)):
            path = target.partition("#")[0].partition("?")[0]
            if not path or path.startswith(("http", "mailto:")) or path.startswith("../docs/"):
                continue
            assert (tmp_path / "store" / path).exists(), (entry["id"], target)
    git_page = (tmp_path / "store" / "git.html").read_text(encoding="utf-8")
    assert "What comes over" in git_page and "With the real tool" in git_page
    assert "needs AV Main" in (tmp_path / "store" / "keras.html").read_text(encoding="utf-8")
    assert (tmp_path / "sitemap.xml").read_text(encoding="utf-8").count("store/") == len(entries)


def test_a_public_plugin_is_labelled_and_a_blocked_one_left_out(tmp_path):
    root = tmp_path / "repo"
    (root / "store" / "plugins").mkdir(parents=True)
    (root / "store" / "admin.json").write_text('{"ids": []}', encoding="utf-8")
    entry = {"id": "csv-registry", "name": "CSV <registry>", "description": "Reads a list.", "label": "public",
             "kind": "source", "publisher": "Someone", "license": "MIT", "repository": "https://example.org/x",
             "status": "deprecated", "reason": "old & unused", "added": "2026-12-29",
             "versions": [{"version": "1.0.0", "sdk": ">=1,<2", "permissions": {"network": ["example.org"]},
                           "files": [{"name": "a.whl", "url": "https://example.org/a.whl", "sha256": "0" * 64}]}]}
    blocked = dict(entry, id="bad", status="blocked")
    for item in (entry, blocked):
        (root / "store" / "plugins" / f'{item["id"]}.json').write_text(json.dumps(item), encoding="utf-8")
    found = {e["id"]: e for e in site.store_entries(root)}
    assert "bad" not in found
    cards = site.store_cards([found["csv-registry"]])
    assert "Public" in cards and "av plugin install csv-registry" in cards and "CSV &lt;registry&gt;" in cards
    detail = site.store_detail(found["csv-registry"])
    assert "Rebuilt from source" not in detail
    newer = dict(found["csv-registry"]["versions"][0], version="1.1.0", attested=True, rebuilt=False)
    both = site.store_detail(dict(found["csv-registry"], versions=[*found["csv-registry"]["versions"], newer]))
    assert "1.1.0" in both and "Attested by its repository" in both and "Rebuilt from source" in both
    assert "network: example.org" in detail and "Deprecated: old &amp; unused" in detail and "What comes over" not in detail
    (root / "store" / "plugins" / "broken.json").write_text("{", encoding="utf-8")
    with pytest.raises(ValueError, match="plugin store has problems"):
        site.store_entries(root)



def test_every_migration_source_is_in_exactly_one_group_of_the_integrations_page(built):
    from av_integrations.plugins import builtin

    listed = [i for _, ids in site.SOURCE_GROUPS for i in ids]
    assert sorted(listed) == sorted(e["id"] for e in builtin.entries() if e["kind"] == "source")
    page = built["integrations.html"]
    for i in listed:
        assert f'href="store/{i}.html"' in page, i
    for e in builtin.entries():
        if e["kind"] == "framework":
            assert f'href="store/{e["id"]}.html"' in page, e["id"]
    assert "{{" not in page


def test_the_migrate_page_is_reachable_and_complete(built):
    page = built["migrate.html"]
    for text in ("Move in without starting over.", "Not a certification by an independent authority",
                 "av migrate certificate verify", "Referenced, not copied"):
        assert text in page
    assert "{{" not in page
    for name in ("index.html", "integrations.html", "lite.html"):
        assert 'href="migrate.html"' in built[name], name
