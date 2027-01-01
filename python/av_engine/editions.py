"""AV Lite / AV Main: which edition is in effect and which commands belong to it. The single source of truth for
the CLI, the daemon, the SDK, the CLI manifest and the generated docs. Stdlib only: it is on the hot path."""
from __future__ import annotations

import functools
import json
import os

from av_areas.registry import COMMANDS as AREA_COMMANDS
from av_engine import fsutil

EDITIONS = ("lite", "main")
SETTINGS = ("lite", "main", "auto")
ENV_VAR = "AV_CLIENT_EDITION"  # tests and CI; not AV_EDITION, which is the server's selfhosted|cloud switch
CONFIG_KEY = "edition"

# Top-level commands of AV Lite. Everything not listed needs AV Main.
_LITE = frozenset("""
    account add auth billing branch bridge capabilities checkout clone cloud commit completion config connection daemon diff doctor driver
    edition fetch file fsck fs gc hardware help import-lightning import-mlflow import-pytorch import-transformers init list-meta log
    login logout ls-files ls-tree merge migrate plugin pull push quiet reflog
    remote reset restore revert rm show stash status switch tag trial unstage update upgrade verify whoami
""".split())

# Every other top-level command. Listed so that a new command cannot be added without choosing its edition.
_MAIN = frozenset("""
    add-user admin aero alerts ask audit backend benchmark blackboard budget canary comment compliance
    context critique device docs eval freeze graph handoff hold idp
    improver incident lessons license lineage list-users math owner page physics
    plan policy project promote prove quant registry remove-user replay-actions review role sandbox
    scheduler scim search secrets storage strategy support support-bundle task tenant test token tools trash
    user watch webhooks webui
""".split())

#: The hand-kept names are those of commands not yet in an area; the areas declare the rest.
LITE_COMMANDS = _LITE | {name for name, entry in AREA_COMMANDS.items() if entry[2] == "lite"}
MAIN_COMMANDS = _MAIN | {name for name, entry in AREA_COMMANDS.items() if entry[2] == "main"}

# Lite groups with Main-only subcommands.
MAIN_SUBCOMMANDS = {
    "auth": frozenset({"add-user", "list-users", "remove-user", "rotate"}),
    "billing": frozenset({"program", "referral", "service", "users"}),
    "driver": frozenset({"kubernetes", "policy"}),
    "driver workload": frozenset({"bind", "bindings", "issuer", "profile", "unbind"}),
    "migrate": frozenset({"export", "import", "org", "worker"}),  # the new-machine transfer and organisation jobs
}

# Options of Lite commands that need AV Main, for the docs and the CLI manifest (each command enforces its own).
MAIN_OPTIONS = {
    "diff": ("--content",),
    "fs": ("mount --profile-name",),
    "gc": ("(no flag: remote registry garbage collection)",),
}

# Capability -> the editions that have it (spec 9.B, the "installed software" layer).
CAPABILITIES = {
    "Repository engine": "lite",
    "Local storage": "lite",
    "CAS verification": "lite",
    "Remote client": "lite",
    "Migration and plugins": "lite",
    "Organisation migration": "main",
    "Registry server": "main",
    "Advanced research tools": "main",
    "Runs and policies": "main",
    "Framework plugins": "main",
    "Enterprise administration": "main",
}

# (feature, AV Lite, AV Main): the website and the docs render this table.
EDITION_TABLE = (
    ("Local versioning", "Included", "Included"),
    ("Offline use", "Included", "Included"),
    ("Basic remote client", "Included", "Included"),
    ("Migration from other tools", "Included", "Included"),
    ("Plugin Store", "Included", "Included"),
    ("Training plugins that commit by themselves", "—", "Included"),
    ("Organisation-wide migration", "—", "Included"),
    ("Legal hold", "—", "Included"),
    ("Registry server", "—", "Included"),
    ("Advanced research tools", "—", "Included"),
    ("Enterprise administration", "—", "Included"),
    ("Managed cloud plans", "Optional", "Available"),
)


# What AV Driver adds: (capability, AV Lite, AV Main, either with AV Driver).
DRIVER_TABLE = (
    ("Versioning, immutable snapshots, remotes", "Included", "Included", "Unchanged"),
    ("Open a version as a folder", "—", "—", "Included"),
    ("Download only what is read", "Layers on request", "Layers on request", "On every read"),
    ("Verified cache shared by repositories", "—", "—", "Included"),
    ("Load models into graphics memory", "—", "—", "Included"),
    ("Containers", "—", "—", "Included"),
    ("Kubernetes volumes with per-pod credentials", "—", "—", "With AV Main"),
    ("Company rules for mounts", "—", "—", "With AV Main"),
)


@functools.lru_cache(maxsize=1)
def main_installed() -> bool:
    """Whether the `aether-vault` distribution (its `av_main` marker) is importable."""
    import importlib.util

    try:
        return importlib.util.find_spec("av_main") is not None
    except (ImportError, ValueError):
        return False


def user_setting() -> str | None:
    """The `edition` stored by `av edition --set`, or None."""
    try:
        value = json.loads((fsutil.USER_CONFIG_DIR / "config.json").read_text(encoding="utf-8")).get(CONFIG_KEY)
    except (OSError, ValueError, AttributeError):
        return None
    return value if value in EDITIONS else None


def describe() -> dict:
    """The effective edition: environment, then the stored setting, then what is installed."""
    requested, source = os.environ.get(ENV_VAR, "").strip().lower(), "environment"
    if requested not in SETTINGS:
        requested, source = user_setting() or "auto", "user config"
    if requested == "auto":
        requested, source = ("main" if main_installed() else "lite"), "installed packages"
    note = None
    if requested == "main" and not main_installed():
        requested, note = "lite", f"AV Main was selected by {source} but the aether-vault package is not installed."
    return {"edition": requested, "source": source, "note": note, "main_installed": main_installed()}


def current() -> str:
    return describe()["edition"]


def is_lite() -> bool:
    return current() == "lite"


def is_lite_command(name: str, subcommand: str | None = None) -> bool:
    return name in LITE_COMMANDS and subcommand not in MAIN_SUBCOMMANDS.get(name, ())  # nested groups gate themselves


def requirement_message(what: str = "This command") -> str:
    return (f"{what} requires AV Main.\n\n"
            "Your repository is fully compatible with AV Main.\n"
            "Install it with:\n\n"
            "av edition --set main        (or: pip install aether-vault)")
