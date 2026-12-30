#!/usr/bin/env python3
"""A Plugin Store submission: read the issue form as data, download the package and check it, write the entry.

    python scripts/store_submit.py --issue body.md --work DIR

`DIR/entry.json` is written only when nothing is wrong; `DIR/report.md` always. No downloaded code is run here: the
workflow runs the plugin's tests afterwards, in a container without network."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for extra in (ROOT / "python", ROOT / "packaging" / "aether-vault-plugin-sdk"):
    sys.path.insert(0, str(extra))

from av_integrations.plugins import PluginRefused, builtin, manager  # noqa: E402

PYPI = "https://pypi.org/pypi/{name}/{version}/json"
INTEGRITY = "https://pypi.org/integrity/{name}/{version}/{filename}/provenance"  # docs.pypi.org/api/integrity, 2026-12-29
MAX_WHEEL = 20 * 1024 * 1024
FIELDS = {"Package name on PyPI": "package", "Version": "version", "Repository": "repository",
          "Licence": "license", "What it does": "description"}
_NAME = re.compile(r"[A-Za-z0-9]([A-Za-z0-9._-]{0,80}[A-Za-z0-9])?\Z")
_VERSION = re.compile(r"[0-9][A-Za-z0-9.+!-]{0,40}\Z")
_REPOSITORY = re.compile(r"https://(github\.com|gitlab\.com|codeberg\.org)/[A-Za-z0-9._/-]{1,200}\Z")


def parse(body: str) -> tuple[dict[str, str], list[str]]:
    """The answers of the issue form, and what is wrong with them. They are only ever data, never part of a command."""
    answers: dict[str, str] = {}
    for block in re.split(r"(?m)^### ", body.replace("\r\n", "\n"))[1:]:
        title, _, value = block.partition("\n")
        if title.strip() in FIELDS:
            answers[FIELDS[title.strip()]] = " ".join(value.split())
    problems = [f"`{title}` is missing" for title, key in FIELDS.items() if answers.get(key) in (None, "", "_No response_")]
    for key, pattern, title in (("package", _NAME, "Package name on PyPI"), ("version", _VERSION, "Version"),
                                ("repository", _REPOSITORY, "Repository")):
        if answers.get(key) and not pattern.match(answers[key]):
            problems.append(f"`{title}` does not have the expected form")
    if len(answers.get("description", "")) > 200:
        problems.append("`What it does` is at most 200 characters")
    if len(re.findall(r"(?m)^- \[[xX]\] ", body)) < 3:
        problems.append("all three confirmations must be ticked")
    return answers, problems


def download(package: str, version: str, into: Path) -> list[Path]:
    """The package and what it needs, wheels only, so nothing of it is built or run."""
    into.mkdir(parents=True, exist_ok=True)
    done = subprocess.run([sys.executable, "-m", "pip", "download", "--disable-pip-version-check", "--only-binary", ":all:",
                           "--dest", str(into), f"{package}=={version}"], capture_output=True, text=True, timeout=600,
                          check=False)
    if done.returncode:
        raise PluginRefused(f"pip could not download {package} {version}: {done.stderr.strip()[-400:]}",
                            reason="compatibility")
    return sorted(into.glob("*.whl"))


def published(name: str, version: str) -> dict[str, dict]:
    """File name -> the record PyPI holds of it."""
    with urllib.request.urlopen(PYPI.format(name=name, version=version), timeout=60) as answer:  # noqa: S310 - fixed https
        return {item["filename"]: item for item in json.load(answer)["urls"]}


def provenance(name: str, version: str, filename: str) -> dict | None:
    """PyPI's attestation record of one file; None when it has none."""
    address = INTEGRITY.format(name=name, version=version, filename=filename)
    request = urllib.request.Request(address, headers={"Accept": "application/vnd.pypi.integrity.v1+json"})
    try:
        with urllib.request.urlopen(request, timeout=60) as answer:  # noqa: S310 - fixed https
            return json.load(answer)
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return None
        raise


def attested(record: dict | None, repository: str) -> bool:
    """Whether a Trusted Publisher of `repository` attested the file. PyPI verified the signature on upload."""
    host, _, path = repository.removeprefix("https://").partition("/")
    kind = {"github.com": "github", "gitlab.com": "gitlab"}.get(host)
    path = path.strip("/").removesuffix(".git").lower()
    return any(str((b.get("publisher") or {}).get("kind", "")).lower() == kind
               and str(b["publisher"].get("repository", "")).lower() == path
               for b in (record or {}).get("attestation_bundles", []))


def entry_for(answers: dict[str, str], wheels: list[Path], lookup=published, attestation=provenance) -> dict:
    """The store entry, or `PluginRefused` saying what is wrong with the package."""
    package = answers["package"].replace("-", "_").lower()
    files, mine = [], []
    for wheel in wheels:
        name, version = wheel.name.split("-")[:2]
        if name.lower() == "aether_vault_plugin_sdk":
            continue  # AV brings it
        if wheel.stat().st_size > MAX_WHEEL:
            raise PluginRefused(f"{wheel.name} is larger than {MAX_WHEEL // 1024 // 1024} MiB", reason="trust")
        if not wheel.name.endswith("-none-any.whl"):
            raise PluginRefused(f"{wheel.name} is built for one platform; only pure Python is listed for now",
                                reason="compatibility")
        record = lookup(name, version).get(wheel.name)
        digest = hashlib.sha256(wheel.read_bytes()).hexdigest()
        if record is None or record["digests"]["sha256"] != digest:
            raise PluginRefused(f"{wheel.name} is not the file PyPI lists", reason="signature")
        own = name.lower() == package
        files.insert(0 if own else len(files), {"name": wheel.name, "url": record["url"], "sha256": digest})  # own first
        if own:
            mine.append(wheel)
    if len(mine) != 1:
        raise PluginRefused(f"the download holds no wheel of {answers['package']}", reason="compatibility")
    manifest = manager.manifest_of(mine, answers["package"])
    for wheel in wheels:  # dependencies are held to the same rules about names and start-up files
        if wheel not in mine and not wheel.name.lower().startswith("aether_vault_plugin_sdk"):
            manager._wheel_contents(wheel, manifest.id)
    if manifest.version != answers["version"]:
        raise PluginRefused(f"plugin.json says version {manifest.version}, the form says {answers['version']}",
                            reason="compatibility")
    if manifest.license != answers["license"]:
        raise PluginRefused(f"plugin.json says licence {manifest.license}, the form says {answers['license']}",
                            reason="compatibility")
    if manifest.id in {entry["id"] for entry in builtin.entries()}:
        raise PluginRefused(f"{manifest.id} is the id of one of AV's own plugins", reason="trust")
    return {"id": manifest.id, "name": manifest.name, "description": answers["description"], "label": "public",
            "kind": manifest.kind, "publisher": manifest.publisher, "license": manifest.license,
            "repository": answers["repository"], "status": "active", "added": time.strftime("%Y-%m-%d"),
            "level": manifest.level, "tested_with": list(manifest.tested_with),
            "versions": [{"version": manifest.version, "sdk": manifest.sdk, "av": manifest.requires.get("av", ""),
                          "python": manifest.requires.get("python", ""), "permissions": dict(manifest.permissions),
                          "attested": attested(attestation(package, manifest.version, mine[0].name), answers["repository"]),
                          "files": files}]}


def merged(old: dict, new: dict) -> dict:
    """A new version of a listed plugin keeps its earlier versions; the publisher cannot change."""
    if old["repository"] != new["repository"]:
        raise PluginRefused(f"{new['id']} is listed from {old['repository']}", reason="trust")
    if old["status"] == "blocked":
        raise PluginRefused(f"{new['id']} is blocked: {old.get('reason', '')}", reason="trust")
    fresh = new["versions"][0]["version"]
    if any(v["version"] == fresh for v in old["versions"]):
        raise PluginRefused(f"{new['id']} {fresh} is already listed", reason="compatibility")
    return {**new, "added": old["added"], "versions": old["versions"] + new["versions"]}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--issue", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--store", type=Path, default=ROOT / "store")
    args = parser.parse_args(argv)
    args.work.mkdir(parents=True, exist_ok=True)
    answers, problems = parse(args.issue.read_text(encoding="utf-8"))
    entry = None
    if not problems:
        try:
            entry = entry_for(answers, download(answers["package"], answers["version"], args.work / "wheels"))
            listed = args.store / "plugins" / f"{entry['id']}.json"
            if listed.is_file():
                entry = merged(json.loads(listed.read_text(encoding="utf-8")), entry)
        except (PluginRefused, OSError, ValueError, KeyError) as error:
            problems.append(str(error))
            entry = None
    report = "## Automatic checks\n\n" + ("\n".join(f"- {p}" for p in problems) if problems else
                                          f"Passed for `{entry['id']}`. The tests run next, without network.")
    if entry:
        report += "\n\nPyPI attestation from that repository: " + ("yes" if entry["versions"][-1]["attested"] else "no") + "."
    (args.work / "report.md").write_text(report + "\n", encoding="utf-8", newline="\n")
    if entry:
        (args.work / "entry.json").write_text(json.dumps(entry, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(report)
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
