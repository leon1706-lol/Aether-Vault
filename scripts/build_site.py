#!/usr/bin/env python3
"""Builds the product site (landing page, pricing, changelog, problems, legal drafts) into a directory (default `site/`).

Everything comes from the repository: the version from `pyproject`/git, the numbers from `development/BENCHMARKS.md`
and the README benchmark table, the entries from `development/CHANGELOG.md` and `development/Probleme.md`.
Prices come from `av_server/plans.json`, addresses and switches from `website/site.config.json`.
The MkDocs site is built separately into `<out>/docs`."""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import re
import shutil
import sys
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "python"))
sys.path.insert(0, str(ROOT / "packaging" / "aether-vault-plugin-sdk"))
from av_engine import editions  # noqa: E402

STORE_DESCRIPTION = "Official and public plugins for Aether-Vault: migration sources, training and workflow plugins."
TESTED = {"real": "With the real tool or real files", "server": "Against a real local server or emulator",
          "live": "Against the public service", "recorded": "With recorded answers, not with a live account",
          "documented": "With files built after the documented format"}
CATEGORIES = {"source": "Migration source", "destination": "Export", "storage": "Storage", "framework": "Training",
              "workflow": "Workflow"}
BADGES = {"admin": "Admin · Verified", "public": "Public"}
# The groups of the Integrations page. A test fails when a migration source is in none of them.
SOURCE_GROUPS = (
    ("Version control", ("git", "dvc", "lakefs", "oxen", "pachyderm", "quilt", "project")),
    ("Experiments and models", ("mlflow", "wandb", "clearml", "comet", "neptune", "aim", "trackio", "sacred", "guild",
                                "tensorboard", "huggingface")),
    ("Model apps", ("ollama", "lmstudio", "comfyui", "downloads")),
    ("Storage and registries", ("folder", "storage", "oci", "github", "gitlab", "kaggle", "zenodo", "openml",
                                "croissant", "package")),
    ("Data and labels", ("delta", "iceberg", "labelstudio", "cvat")),
    ("Cloud ML platforms", ("sagemaker", "vertex", "azureml", "databricks")),
)

WEBSITE = ROOT / "website"
# Shared with the desktop app, so both show the same install commands.
INSTALL = json.loads((ROOT / "webui" / "src" / "lib" / "installOptions.json").read_text(encoding="utf-8"))
REPO = "leon1706-lol/Aether-Vault"
REPO_URL = f"https://github.com/{REPO}"
DOWNLOAD = f"{REPO_URL}/releases/latest/download/"

_RELEASE = re.compile(r"^## (v[\dx.]+) — (\d{4}-\d{2}-\d{2}) · (.+)$|^## (v[\dx.]+) — (.+)$")
_HEADING = re.compile(r"^### (Added|Changed|Fixed)\s*$")
_PROBLEM = re.compile(r"^### (\d+)\. (.+)$", re.M)
_BOLD = re.compile(r"\*\*(.+?)\*\*")
_CODE = re.compile(r"`([^`]+)`")
_LINK = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")
_BENCH_ROW = re.compile(r"^\|\s*(\d+)\s*\|\s*(.+?)\s*\|\s*(.+?)\s*\|\s*(.*?)\s*\|\s*$")
_FILE_VERSION = re.compile(r"^version\s*=\s*\"([^\"]+)\"", re.M)


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8").replace("\r\n", "\n")


def inline(text: str) -> str:
    """Escapes text, then turns `code`, **bold** and [links](url) into HTML."""
    out = html.escape(text, quote=False)
    out = _CODE.sub(lambda m: f"<code>{m.group(1)}</code>", out)
    out = _BOLD.sub(lambda m: f"<strong>{m.group(1)}</strong>", out)
    return _LINK.sub(lambda m: f'<a href="{m.group(2).replace(chr(34), "&quot;")}">{m.group(1)}</a>', out)


def parse_changelog(text: str) -> list[dict]:
    """Releases, newest first: version, date, phase, one-line summary, and bullets per Added/Changed/Fixed."""
    releases: list[dict] = []
    section = None
    for line in text.split("\n"):
        release = _RELEASE.match(line)
        if release:
            dated = release.group(1) is not None
            releases.append({"version": release.group(1 if dated else 4), "date": release.group(2) if dated else "",
                             "phase": release.group(3 if dated else 5), "summary": "", "sections": {}})
            section = None
            continue
        if not releases:
            continue
        heading = _HEADING.match(line)
        if heading:
            section = heading.group(1)
            releases[-1]["sections"][section] = []
        elif line.startswith("- ") and section:
            releases[-1]["sections"][section].append(line[2:].strip())
        elif line.strip() and not releases[-1]["summary"] and section is None and not line.startswith("#"):
            releases[-1]["summary"] = line.strip()
        elif line.startswith("  ") and section and releases[-1]["sections"][section]:
            releases[-1]["sections"][section][-1] += " " + line.strip()
    return releases


def parse_problems(text: str) -> list[dict]:
    problems: list[dict] = []
    for block in re.split(r"\n---\n", text):
        match = _PROBLEM.search(block)
        if not match:
            continue
        severity = re.search(r"\*\*Severity:\*\*\s*(.+?)\s*·\s*\*\*Status:\*\*\s*(.+)", block)
        fields = {name: " ".join(body.split()) for name, body in
                  re.findall(r"\*\*(Problem|Fix|Verification):\*\*\s*(.*?)(?=\n\*\*(?:Problem|Fix|Verification):|\Z)", block, re.S)}
        problems.append({"number": int(match.group(1)), "title": match.group(2).strip(),
                         "severity": severity.group(1) if severity else "", "status": severity.group(2) if severity else "",
                         **{key.lower(): fields.get(key, "") for key in ("Problem", "Fix", "Verification")}})
    return problems


def severity_class(severity: str) -> str:
    if "CI" in severity or "red CI" in severity:
        return "ci"
    number = re.match(r"(\d+)\s*/\s*10", severity)
    score = int(number.group(1)) if number else 0
    return "high" if score >= 7 else "medium" if score >= 4 else "low"


def status_class(status: str) -> str:
    """Only `fixed` and `closed` count as done; a status nobody recognises is open."""
    for word in ("partial", "fixed", "closed"):
        if word in status:
            return word
    return "open"


def severity_score(severity: str) -> int:
    number = re.match(r"(\d+)\s*/\s*10", severity)
    return int(number.group(1)) if number else 0


def is_done(problem: dict) -> bool:
    return status_class(problem["status"]) in ("fixed", "closed")


def open_first(problems: list[dict]) -> list[dict]:
    return sorted(problems, key=lambda p: (is_done(p), -severity_score(p["severity"]), -p["number"]))


def parse_benchmarks(readme: str) -> list[dict]:
    """The README's benchmark table: number, name, result against the best competitor, notes."""
    block = re.search(r"<!-- AV:BENCH_TABLE_START -->(.*?)<!-- AV:BENCH_TABLE_END -->", readme, re.S)
    rows = []
    for line in (block.group(1) if block else "").split("\n"):
        match = _BENCH_ROW.match(line)
        if match:
            rows.append({"number": match.group(1), "name": match.group(2), "result": match.group(3), "notes": match.group(4)})
    return rows


def headline_numbers(rows: list[dict]) -> dict[str, str]:
    """Hero figures taken from the table; a figure that is not in the table is left out rather than guessed."""
    figures: dict[str, str] = {}
    for row in rows:
        speed = re.search(r"~?([\d.]+)[–-]?[\d.]*x faster than Git LFS", row["result"])
        if row["number"] == "1" and speed:
            figures["hashing"] = f"{speed.group(1)}×"
        saved = re.search(r"\*\*(\d+)% smaller\*\*", row["result"])
        if row["number"] == "7" and saved:
            figures["storage"] = f"{saved.group(1)}%"
        clone = re.search(r"~?([\d.]+)x faster than", row["result"])
        if row["number"] == "5" and clone:
            figures["clone"] = f"{clone.group(1)}×"
    return figures


def project_version(root: Path = ROOT) -> str:
    """The newest CHANGELOG release; the release gate checks that it matches the tag being published."""
    newest = parse_changelog(read(root / "development" / "CHANGELOG.md"))
    return newest[0]["version"] if newest else "v0.0.0"


def render_release(release: dict, latest: bool) -> str:
    parts = [f'<article class="entry reveal"><div class="when"><b>{html.escape(release["version"])}'
             f'{"<span class=tag>Latest</span>" if latest else ""}</b>{html.escape(release["date"])}<br>{html.escape(release["phase"])}</div><div>']
    if release["summary"]:
        parts.append(f'<p class="summary">{inline(release["summary"])}</p>')
    for name in ("Added", "Changed", "Fixed"):
        bullets = release["sections"].get(name)
        if bullets:
            parts.append(f"<h4>{name}</h4><ul>" + "".join(f"<li>{inline(b)}</li>" for b in bullets) + "</ul>")
    parts.append("</div></article>")
    return "".join(parts)


def render_problem(problem: dict) -> str:
    sev, state = severity_class(problem["severity"]), status_class(problem["status"])
    rows = "".join(f"<dt>{label}</dt><dd>{inline(problem[key])}</dd>" for label, key in
                   (("Problem", "problem"), ("Fix", "fix"), ("Verified", "verification")) if problem[key])
    plain = re.sub(r"[`🟢🟡🔴]", "", problem["status"]).strip()
    return (f'<article class="problem" data-severity="{sev}" data-status="{state}" data-done="{int(is_done(problem))}" '
            f'data-score="{severity_score(problem["severity"])}" data-number="{problem["number"]}" id="p{problem["number"]}">'
            f'<h3>#{problem["number"]} · {inline(problem["title"])} <span class="tag">{state}</span></h3><div class="meta">'
            f'<span class="sev {sev}">{html.escape(problem["severity"])}</span><span class="sev">{html.escape(plain)}</span></div>'
            f"<dl>{rows}</dl></article>")


def render_bench(rows: list[dict]) -> str:
    body = "".join(f"<tr><td class=mono>{html.escape(r['number'])}</td><td>{inline(r['name'])}</td><td>{inline(r['result'])}</td></tr>" for r in rows)
    return f'<table class="bench"><thead><tr><th>#</th><th>Benchmark</th><th>Versus the best competitor</th></tr></thead><tbody>{body}</tbody></table>'


FEATURES = {
    "local": "Everything local and offline", "pin": "PIN lock", "shared_project": "Shared project",
    "roles": "Roles", "reviews": "Reviews", "rsi": "Self-improvement tools", "join_code": "Join code",
    "cloud_sync": "Cloud sync and backup", "commercial_license": "Commercial license", "ask": "av ask",
    "alerts": "Alerts", "trash": "Trash", "email_support": "Email support", "cloud_workspace": "Shared cloud workspace",
    "comments": "Comments and mentions", "activity_feed": "Activity feed", "weekly_report": "Weekly report",
    "audit_export": "Audit export", "support": "Support", "sso": "Single sign-on", "scim": "SCIM provisioning",
    "project_permissions": "Project permissions", "org_rules": "Company rules",
    "compliance_pack": "Compliance evidence pack", "own_storage": "Your own storage bucket",
    "cold_storage": "Cold storage", "priority_support": "Priority support", "license_keys": "License keys",
    "dedicated_help": "Dedicated server or on-premise help", "response_times": "Agreed response times",
    "personal_contact": "Personal contact",
}
GROUPS = {"individual": ("private", "pro", "cooperation"), "teamplans": ("team", "enterprise", "enterprise_plus")}


def money(cents: int) -> str:
    return f"€{cents // 100:,}" + (f".{cents % 100:02d}" if cents % 100 else "")


def feature_label(key: str, catalog: dict) -> str:
    return html.escape(FEATURES.get(key, key.replace("_", " "))) + (
        " <em>(Coming soon)</em>" if key in catalog.get("soon", []) else "")


def price_line(cents: int, rate: int, country: str) -> str:
    gross = cents + (2 * cents * rate + 10_000) // 20_000
    return (f'<span data-net="{cents}">{money(cents)} plus VAT · {money(gross)} incl. {rate / 100:g}% VAT '
            f"({html.escape(country)})</span>")


def storage_note(plan: dict) -> str:
    size = plan["storage_gb"] or plan["storage_per_user_gb"]
    if not size:
        return ""
    text = f"{size / 1000:g} TB" if size >= 1000 else f"{size} GB"
    return f"<li>{text} storage{' per user' if plan['storage_per_user_gb'] else ''}</li>"


def plan_button(plan_id: str, paid: bool, config: dict) -> str:
    if not paid:
        return ('<a class="btn" href="index.html#download">Install AV Lite</a>'
                '<p class="muted">Server features (reviews, self-improvement, team accounts) need AV Main</p>')
    if config["cloud_live"]:
        command = "av billing upgrade " + plan_id if plan_id != "enterprise_plus" else "av support ticket create"
        return (f'<a class="btn primary" href="#" data-copy="{command}"><code>{command}</code></a>'
                '<p class="muted">Works with AV Lite and AV Main</p>')
    buttons = f'<a class="btn primary" href="{html.escape(config["waitlist_url"])}">Join the waitlist</a>'
    if config["contact_email"]:
        buttons += f'<a class="btn" href="mailto:{html.escape(config["contact_email"])}">Write to us</a>'
    return buttons


def amount(cents: int) -> str:
    """The large price of a card; the page shows it with VAT to a private buyer and without to a company."""
    return f'<span data-amount="{cents}">{money(cents)}</span>'


def render_plan(plan_id: str, catalog: dict, config: dict, rate: int) -> str:
    plan, order = catalog["plans"][plan_id], catalog["order"]
    cents = plan["per_user"] or plan["base"]
    country = config["vat_example"]["name"]
    if not cents:
        price, note = "Free", "self-hosted, on your own machines"
    else:
        price = ("from " if plan_id == "enterprise_plus" else "") + amount(cents)
        if plan["per_user"] and plan["base"]:
            note = (f"a month for {plan['included_users']} users, then {money(plan['per_user'])} per user · "
                    + price_line(plan["base"], rate, country))
            price = amount(plan["base"])
        else:
            unit = "per user a month, up to " + str(plan["max_users"]) + " users" if plan["per_user"] else "a month"
            note = f"{unit} · " + price_line(cents, rate, country)
    below = order[:order.index(plan_id)]
    bullets = (f"<li>Everything in {html.escape(catalog['plans'][below[-1]]['title'])}</li>" if below else "")
    bullets += "".join(f"<li>{feature_label(f, catalog)}</li>" for f in plan["features"]) + storage_note(plan)
    return (f'<article class="plan{" highlight" if plan_id == "team" else ""}" id="plan-{plan_id}">'
            f'<h3>{html.escape(plan["title"])}</h3><p class="price">{price}</p><p class="per">{note}</p>'
            f"<ul>{bullets}</ul>{plan_button(plan_id, bool(cents), config)}</article>")


def render_compare(catalog: dict) -> str:
    order = catalog["order"]
    head = "".join(f"<th scope=col>{html.escape(catalog['plans'][p]['title'])}</th>" for p in order)
    rows = []
    for index, plan_id in enumerate(order):
        for feature in catalog["plans"][plan_id]["features"]:
            cells = "".join(f"<td>{'&#10003;' if i >= index else '&ndash;'}</td>" for i in range(len(order)))
            rows.append(f"<tr><th scope=row>{feature_label(feature, catalog)}</th>{cells}</tr>")
    return f'<table class="compare"><thead><tr><th>Feature</th>{head}</tr></thead><tbody>{"".join(rows)}</tbody></table>'


def _card(title: str, text: str) -> str:
    return f'<article class="plan"><h3>{html.escape(title)}</h3><p class="muted">{text}</p></article>'


def render_programs(catalog: dict) -> str:
    rules = catalog["discounts"]
    return "".join((
        _card("Founding customers", f"{rules['founding']['percent']}% off Pro, Team or Enterprise for the first "
              f"{rules['founding']['limit']} paying customers, for as long as the subscription runs."),
        _card("University and students", f"{rules['academic']['percent']}% off Team, renewed yearly. "
              "<code>av billing program academic</code>"),
        _card("Startups", f"{rules['startup']['percent']}% off Enterprise for {rules['startup']['months']} months, "
              f"up to {rules['startup']['max_users']} people. <code>av billing program startup</code>"),
        _card("Referrals", "One free month for both of you after your friend's first paid invoice, at most "
              f"{rules['referral']['per_year']} a year. <code>av billing referral</code>"),
    ))


def render_services(catalog: dict) -> str:
    return "".join(_card(s["title"], f"{money(s['base'])} plus VAT"
                         + (" (once free with Enterprise)" if key == "onboarding" else ""))
                   for key, s in catalog["services"].items())


def trial_note(catalog: dict) -> str:
    trial = catalog["trial"]
    return (f"{trial['days']} days of {catalog['plans'][trial['plan']]['title']} free, up to {trial['max_users']} "
            f"users and {trial['storage_gb']} GB, without payment data.")


def fill_legal(text: str, legal: dict) -> tuple[str, list[str]]:
    """(page, missing details): an empty detail is shown as a marked gap."""
    missing: list[str] = []

    def put(match: re.Match) -> str:
        value = legal.get(match.group(1), "").strip()
        if value:
            return html.escape(value)
        missing.append(match.group(1))
        return f'<mark class="gap">[{match.group(1).replace("_", " ")}]</mark>'

    return re.sub(r"\{\{legal:(\w+)\}\}", put, text), missing


DESCRIPTION = ("Content-addressed version control for model checkpoints, datasets and training runs. "
               "Start local with AV Lite, grow into AV Main. Works offline.")
DRIVER_DESCRIPTION = ("AV Driver: open any version of your Aether Vault data as a folder, read only what you need, verified. "
                      "An optional part of AV Lite and AV Main.")
MAIN_DESCRIPTION = ("AV Main: the registry server, research tools, policies and administration around your Aether Vault "
                    "repositories.")
INTEGRATIONS_DESCRIPTION = ("Migration sources, training plugins, storage, containers and data tools that work with "
                            "Aether-Vault.")
MIGRATE_DESCRIPTION = ("Bring files, versions, runs and models from the tools you use now into Aether-Vault, checked file "
                       "by file.")
LITE_DESCRIPTION = ("AV Lite: local-first artifact version control for ML. No server, no account, same repository "
                    "format as AV Main.")

LEGAL_PAGES = {"imprint": "Imprint", "privacy": "Privacy", "terms": "Terms", "withdrawal": "Right of withdrawal",
               "cancel": "Cancel contracts", "dpa": "Data processing agreement"}

def legal_gaps(root: Path) -> set[str]:
    """The details website/site.config.json still has to give the legal pages."""
    legal = json.loads((root / "website" / "site.config.json").read_text(encoding="utf-8"))["legal"]
    return {name for page_name in LEGAL_PAGES for name in fill_legal(
        (root / "website" / "templates" / "legal" / f"{page_name}.html").read_text(encoding="utf-8"), legal)[1]}


_OS_BUILDS = {
    "Windows": (("Installer (.exe)", "Aether-Vault_x64-setup.exe"), ("MSI", "Aether-Vault_x64.msi")),
    "macOS": (("Universal (.dmg)", "Aether-Vault_universal.dmg"),),
    "Linux": (("AppImage", "Aether-Vault_amd64.AppImage"), (".deb", "Aether-Vault_amd64.deb"),
              (".rpm", "Aether-Vault.x86_64.rpm")),
}
def copy_button(command: str, label: str = "", primary: bool = False) -> str:
    text = html.escape(command)
    return (f'<a class="btn{" primary" if primary else ""}" href="#" data-copy="{text}">'
            f'{html.escape(label) + ": " if label else ""}<code>{text}</code></a>')


def install_cards() -> str:
    """The three ways to install `av`, AV Lite first."""
    cards = "".join(
        f'<div class="col{" recommended" if o["recommended"] else ""}"><h4>{html.escape(o["label"])}'
        f'{" <span class=tag>Recommended</span>" if o["recommended"] else ""}</h4>'
        f'{copy_button(o["command"], primary=o["recommended"])}<p class="muted">{html.escape(o["note"])}</p></div>'
        for o in INSTALL["options"])
    return (f'<div class="dl install" data-stagger>{cards}</div>'
            f'{addon_cards()}'
            f'<p class="muted">Python 3.11 to 3.14 on Windows, macOS and Linux. {html.escape(INSTALL["switchNote"])}</p>'
            f'<details><summary>Upgrading from 1.13 or older?</summary><p class="answer">'
            f'{html.escape(INSTALL["upgradeNote"])}</p></details>')


def desktop_columns() -> str:
    columns = "".join(
        f'<div class="col"><h4>{name}</h4>' + "".join(
            f'<a class="btn{" primary" if i == 0 else ""}" href="{DOWNLOAD}{file}">{label}</a>'
            for i, (label, file) in enumerate(builds)) + "</div>" for name, builds in _OS_BUILDS.items())
    return f'<div class="dl" data-stagger>{columns}</div>'


_USES_CLI = ('<p class="muted">The app uses the <code>av</code> command from step 1. With AV Lite it opens your local '
             'repositories; with AV Main it also shows the registry dashboard.</p>')
_UNSIGNED = ('<p class="muted">SHA-256 checksums are attached to every release. The installers are not code-signed: '
             "on Windows choose More info, then Run anyway; on macOS right-click the app and choose Open.</p>")
_DOCKER = ('<div class="codebar"><code>docker pull ghcr.io/leon1706-lol/aether-vault-engine:latest</code>'
           "<code>docker pull 12leon/aether-vault-engine:latest</code></div>")


def download_section(live: bool) -> str:
    """The one place to install from. `live` only decides whether desktop installers are offered."""
    desktop = (desktop_columns() + _USES_CLI + _UNSIGNED) if live else \
        '<p class="muted">Desktop installers are not published yet.</p>'
    body = ('<p class="eyebrow">Install</p><h2 class="reveal">'
            + ("Pick a build. Run it." if live else "One command.") + "</h2>"
            "<h3>1. Install the <code>av</code> command</h3>" + install_cards()
            + "<h3>2. Optional: the desktop app</h3>" + desktop
            + "<h3>3. Optional, AV Main: run your own registry</h3>" + _DOCKER
            + '<p class="muted">The registry is part of AV Main.</p>')
    return f'<section id="download"><div class="wrap">\n  {body}\n</div></section>'


def edition_table() -> str:
    body = "".join(f"<tr><th scope=row>{html.escape(name)}</th><td>{lite}</td><td>{main}</td></tr>"
                   for name, lite, main in editions.EDITION_TABLE)
    return ('<div class="scroll"><table class="bench editions"><thead><tr><th></th><th scope=col>AV Lite</th>'
            f'<th scope=col>AV Main</th></tr></thead><tbody>{body}</tbody></table></div>')


def driver_table() -> str:
    body = "".join(f"<tr><th scope=row>{html.escape(name)}</th><td>{lite}</td><td>{main}</td><td>{driver}</td></tr>"
                   for name, lite, main, driver in editions.DRIVER_TABLE)
    return ('<div class="scroll"><table class="bench driver"><thead><tr><th></th><th scope=col>AV Lite</th>'
            f'<th scope=col>AV Main</th><th scope=col>With AV Driver</th></tr></thead><tbody>{body}</tbody></table></div>')


def addon_cards() -> str:
    """Optional parts on top of an edition."""
    return "".join(f'<p>{copy_button(o["command"])} <span class="muted">{html.escape(o["label"])}: '
                   f'{html.escape(o["note"])}</span></p>' for o in INSTALL["addons"])


def source_table() -> str:
    """Every migration source, from the adapters themselves, so the page cannot differ from the code."""
    from av_integrations.plugins import builtin

    entries = {e["id"]: e for e in builtin.entries() if e["kind"] == "source"}
    out = []
    for group, ids in SOURCE_GROUPS:
        rows = "".join(
            f'<tr><th scope=row><a href="store/{i}.html">{_title(entries[i])}</a></th>'
            f'<td>{inline(entries[i]["description"])}</td>'
            f'<td>{", ".join(TESTED[t] for t in entries[i]["tested_with"])}</td></tr>' for i in ids)
        note = ('<p class="muted">Tested with recorded answers, not with a live account.</p>'
                if group == "Cloud ML platforms" else "")
        out.append(f'<h3>{group}</h3>{note}<div class="scroll"><table class="bench sources"><thead><tr>'
                   f'<th scope=col>Source</th><th scope=col>What comes over</th><th scope=col>Tested with</th></tr></thead>'
                   f'<tbody>{rows}</tbody></table></div>')
    return "".join(out)


def framework_table() -> str:
    from av_integrations.plugins import builtin

    rows = "".join(f'<tr><th scope=row><a href="store/{e["id"]}.html">{_title(e)}</a></th><td>{inline(e["description"])}</td></tr>'
                   for e in builtin.entries() if e["kind"] == "framework")
    return ('<div class="scroll"><table class="bench sources"><thead><tr><th scope=col>Framework</th>'
            f'<th scope=col>What it does</th></tr></thead><tbody>{rows}</tbody></table></div>')


def store_entries(root: Path) -> list[dict]:
    """AV's own plugins, read from the code, and the public ones listed in `store/`."""
    from av_integrations.plugins import builtin

    listed: list[dict] = []
    if (root / "store" / "admin.json").is_file():
        sys.path.insert(0, str(ROOT / "scripts"))
        import build_store

        listed, problems = build_store.check(root / "store", {e["id"] for e in builtin.entries()})
        if problems:
            raise ValueError("the plugin store has problems: " + "; ".join(problems))
    return builtin.entries() + [e for e in listed if e["status"] != "blocked"]


def _title(entry: dict) -> str:
    return html.escape(entry.get("title") or entry["name"])


def _description(entry: dict) -> str:
    """AV's own texts may use links and code; another author's words are shown as written."""
    return inline(entry["description"]) if entry.get("included") else html.escape(entry["description"])


def _badge(entry: dict) -> str:
    return f'<span class="badge {entry["label"]}">{BADGES[entry["label"]]}</span>'


def _install(entry: dict) -> str:
    if entry.get("included"):
        need = ", needs AV Main" if entry.get("edition") == "main" else ""
        return f'<span class="muted">Included{need}</span>'
    return f'<code>av plugin install {html.escape(entry["id"])}</code>'


def store_cards(entries: list[dict]) -> str:
    cards = []
    for e in sorted(entries, key=lambda e: (e["label"] != "admin", (e.get("title") or e["name"]).lower())):
        words = f'{e["id"]} {e.get("title", "")} {e["description"]}'.lower()
        cards.append(
            f'<article class="plugin" data-label="{e["label"]}" data-kind="{e["kind"]}" data-words="{html.escape(words)}">'
            f'<h3><a href="store/{e["id"]}.html">{_title(e)}</a></h3>{_badge(e)}<p>{_description(e)}</p>'
            f'<p class="meta">{CATEGORIES[e["kind"]]} · {html.escape(e["license"])}</p><p class="meta">{_install(e)}</p></article>')
    return "".join(cards)


def store_detail(entry: dict) -> str:
    """One plugin's page. What comes over is the adapter's own table, so page and behaviour cannot differ."""
    from av_integrations.adapters import SOURCES

    version = (entry.get("versions") or [{}])[-1]  # newest: an accepted version is appended
    rows = [("Publisher", html.escape(entry["publisher"])), ("Licence", html.escape(entry["license"])),
            ("Category", CATEGORIES[entry["kind"]]),
            ("Edition", "AV Main" if entry.get("edition") == "main" else "AV Lite and AV Main"),
            ("Version", html.escape(str(version.get("version", "")))),
            ("Tested", ", ".join(TESTED[t] for t in entry.get("tested_with", []) if t in TESTED))]
    rows += [(label, html.escape(str(entry[key]))) for key, label in (
        ("platforms", "Operating systems"), ("source_versions", "Versions of the other tool"), ("needs", "Needs"),
        ("signature", "Signing")) if entry.get(key)]
    if entry.get("checked_against"):
        address, date = entry["checked_against"]
        rows.append(("Format checked", f'<a href="{html.escape(address)}">official description</a>, {html.escape(date)}'))
    if version.get("permissions"):
        rows.append(("Permissions", html.escape("; ".join(
            f"{key}: {', '.join(map(str, value)) if isinstance(value, list) else value}"
            for key, value in version["permissions"].items()))))
    for key, label in (("attested", "Attested by its repository"), ("rebuilt", "Rebuilt from source")):
        if key in version:
            rows.append((label, "yes" if version[key] else "no"))
    if version.get("sdk"):
        rows.append(("Plugin SDK", html.escape(str(version["sdk"]))))
    if entry.get("repository"):
        rows.append(("Source code", f'<a href="{html.escape(entry["repository"])}">repository</a>'))
    table = "".join(f"<tr><th scope=row>{name}</th><td>{value}</td></tr>" for name, value in rows if value)
    extra = ""
    mapping = SOURCES[entry["id"]].MAPPING if entry.get("included") and entry["id"] in SOURCES else ()
    if mapping:
        kept = "".join(f"<li>{html.escape(f.source)}" + (f' <span class="muted">({html.escape(f.note)})</span>'
                                                        if f.note else "") + "</li>"
                       for f in mapping if f.kind != "not-mapped")
        left = "".join(f"<li>{html.escape(f.source)}</li>" for f in mapping if f.kind == "not-mapped")
        extra = f"<h2>What comes over</h2><ul>{kept}</ul>" + (f"<h2>What does not</h2><ul>{left}</ul>" if left else "")
    note = f'<p class="muted">Deprecated: {html.escape(entry.get("reason", ""))}</p>' if entry.get("status") == "deprecated" else ""
    return (f'<main><div class="wrap legal" style="padding-top:6rem;padding-bottom:4rem">'
            f'<p><a href="store.html">Plugin Store</a></p><h1>{_title(entry)}</h1>{_badge(entry)}'
            f'<p class="lead">{_description(entry)}</p><p>{_install(entry)}</p>{note}'
            f'<div class="scroll"><table class="bench">{table}</table></div>{extra}</div></main>')


def page(template: str, **values: str) -> str:
    out = template
    for key, value in values.items():
        out = out.replace("{{" + key + "}}", value)
    return out


def asset_mark(name: str) -> str:
    """Added to asset addresses: browsers keep a saved copy until its address changes, so a new page could meet an
    old stylesheet or script."""
    return hashlib.sha256((ROOT / "website" / "assets" / name).read_bytes()).hexdigest()[:8]


def build(out: Path, root: Path = ROOT, version: str | None = None) -> list[str]:
    """Writes the site into `out`; returns the relative paths written."""
    templates = root / "website" / "templates"
    version = version or project_version(root)
    releases = parse_changelog(read(root / "development" / "CHANGELOG.md"))
    problems = parse_problems(read(root / "development" / "Probleme.md"))
    rows = parse_benchmarks(read(root / "README.md"))
    figures = headline_numbers(rows)
    layout = read(templates / "layout.html")
    config = json.loads(read(root / "website" / "site.config.json"))
    catalog = json.loads(read(root / "python" / "av_server" / "plans.json"))
    site_url = config["site_url"].rstrip("/") + "/"
    rate = catalog["vat_basis_points"][config["vat_example"]["country"]]
    live = config["cloud_live"]
    common = {"mark": asset_mark("logo.png"), "css_mark": asset_mark("site.css"), "js_mark": asset_mark("site.js"),
              "version": html.escape(version), "repo": REPO_URL, "site_url": html.escape(site_url),
              "download": DOWNLOAD, "nav_action": "Download" if config["downloads_live"] else "Install"}
    # The waitlist is offered in the header, the footer and the teams section until the cloud is live.
    waitlist = html.escape(config["waitlist_url"])
    common["waitlist_link"] = "" if live else f'<a href="{waitlist}">Waitlist</a>'
    common["waitlist_button"] = "" if live else f' <a class="btn primary" href="{waitlist}">Join the cloud waitlist</a>'
    cloud_answer = ("Yes. Cloud sync is off until you switch it on with <code>av cloud on</code>." if live else
                    f'Not yet. It is built and will open later; <a href="{html.escape(config["waitlist_url"])}">join '
                    "the waitlist</a>. Self-hosting works today.")
    status_note = "" if live else "The cloud is not open yet; paid plans start when it does."

    def wrap(name: str, title: str, body: str, description: str = DESCRIPTION) -> str:
        return page(layout, title=html.escape(title), body=body, description=html.escape(description), **common)

    pages = {
        "index.html": wrap("index", "Aether-Vault — version control for ML artifacts", page(
            read(templates / "index.html"), hashing=figures.get("hashing", "—"), storage=figures.get("storage", "—"),
            clone=figures.get("clone", "—"), bench=render_bench(rows),
            download_section=download_section(config["downloads_live"]), trial_note=trial_note(catalog), cloud_answer=cloud_answer, **common)),
        "lite.html": wrap("lite", "AV Lite — Aether-Vault", page(
            read(templates / "lite.html"), edition_table=edition_table(), driver_table=driver_table(),
            lite_command=copy_button(INSTALL["options"][0]["command"], primary=True),
            main_only=str(len(editions.MAIN_COMMANDS)), **common), LITE_DESCRIPTION),
        "main.html": wrap("main", "AV Main — Aether-Vault", read(templates / "main.html"), MAIN_DESCRIPTION),
        "integrations.html": wrap("integrations", "Integrations — Aether-Vault", page(
            read(templates / "integrations.html"), source_table=source_table(), framework_table=framework_table()),
            INTEGRATIONS_DESCRIPTION),
        "migrate.html": wrap("migrate", "Migrate — Aether-Vault", read(templates / "migrate.html"), MIGRATE_DESCRIPTION),
        "driver.html": wrap("driver", "AV Driver — Aether-Vault", page(
            read(templates / "driver.html"), driver_table=driver_table(), **common), DRIVER_DESCRIPTION),
        "pricing.html": wrap("pricing", "Pricing — Aether-Vault", page(
            read(templates / "pricing.html"), status_note=status_note, trial_note=trial_note(catalog),
            overage=money(catalog["plans"]["pro"]["overage_cents_per_gb"]), edition_table=edition_table(),
            compare=render_compare(catalog), driver_table=driver_table(), programs=render_programs(catalog), services=render_services(catalog),
            plans_json=json.dumps({"plans": catalog["plans"], "vat": {
                "name": config["vat_example"]["name"], "basis_points": rate}}).replace("<", "\\u003c"),
            **{group: "".join(render_plan(i, catalog, config, rate) for i in ids) for group, ids in GROUPS.items()},
        )).replace("</body>", f'<script src="assets/pricing.js?v={asset_mark("pricing.js")}" defer></script>\n</body>'),
        "changelog.html": wrap("changelog", "Changelog — Aether-Vault", page(
            read(templates / "changelog.html"), entries="".join(render_release(r, i == 0) for i, r in enumerate(releases)), **common)),
        "problems.html": wrap("problems", "Problems — Aether-Vault", page(
            read(templates / "problems.html"), entries="".join(render_problem(p) for p in open_first(problems)),
            total=str(len(problems)), open=str(sum(1 for p in problems if not is_done(p))), **common)),
    }
    gaps: set[str] = set()
    for name, title in LEGAL_PAGES.items():
        text, missing = fill_legal(read(templates / "legal" / f"{name}.html"), config["legal"])
        gaps.update(missing)
        pages[f"{name}.html"] = wrap(name, f"{title} — Aether-Vault",
                                     f'<main><div class="wrap legal" style="padding-top:6rem;padding-bottom:4rem">{text}</div></main>')
    if live and gaps:
        raise ValueError("cloud_live is on but the legal pages still have gaps: " + ", ".join(sorted(gaps)))
    plugins = [dict(e, versions=[{"version": version.lstrip("v")}]) if e.get("included") else e for e in store_entries(root)]
    pages["store.html"] = wrap("store", "Plugin Store — Aether-Vault", page(
        read(templates / "store.html"), cards=store_cards(plugins), count=str(len(plugins)), **common),
        STORE_DESCRIPTION).replace("</body>", f'<script src="assets/store.js?v={asset_mark("store.js")}" defer></script>\n</body>')
    for entry in plugins:
        below = wrap("store", f'{entry.get("title") or entry["name"]} — Plugin Store', store_detail(entry), STORE_DESCRIPTION)
        pages[f'store/{entry["id"]}.html'] = re.sub(r'(href|src)="(?!https?:|mailto:|#|data:)', r'\1="../', below)
    out.mkdir(parents=True, exist_ok=True)
    shutil.rmtree(out / "store", ignore_errors=True)
    (out / "store").mkdir()
    written = []
    for name, content in pages.items():
        (out / name).write_bytes(content.encode("utf-8"))
        written.append(name)
    assets = out / "assets"
    if assets.exists():
        shutil.rmtree(assets)
    shutil.copytree(root / "website" / "assets", assets)
    written.append("assets/")
    host = urlsplit(site_url).hostname or ""
    cname = out / "CNAME"
    if host.endswith(".github.io"):
        cname.unlink(missing_ok=True)
    else:
        cname.write_bytes(f"{host}\n".encode())
        written.append("CNAME")
    (out / ".nojekyll").write_bytes(b"")
    urls = "".join(f"<url><loc>{site_url}{n if n != 'index.html' else ''}</loc></url>" for n in pages)
    (out / "sitemap.xml").write_bytes(
        f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>'.encode())
    (out / "robots.txt").write_bytes(f"User-agent: *\nAllow: /\nSitemap: {site_url}sitemap.xml\n".encode())
    return written + [".nojekyll", "sitemap.xml", "robots.txt"]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default="site", help="output directory")
    parser.add_argument("--version", help="version label (default: newest CHANGELOG release)")
    args = parser.parse_args(argv)
    written = build(Path(args.out), version=args.version)
    print(f"wrote {len(written)} items to {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
