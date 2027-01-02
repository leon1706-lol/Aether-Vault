"""Shared pretty-terminal rendering helpers for the av CLI.

Centralizes the rich/questionary calls so `init`, `webui`, `update`, and the REPL all render
consistently instead of each hand-rolling their own click.secho color/emoji prefixes.
"""

from __future__ import annotations

import importlib.util
import os
import sys

import click

from av_engine.fsutil import get_version as _get_version  # re-exported for existing callers

# An environment whose install predates these deps would otherwise hit a raw
# ModuleNotFoundError partway through this file's imports -- lists every missing package
# at once rather than crashing on the first and rediscovering the rest one retry at a time.
_missing_deps: list[str] = []
# questionary pulls in prompt_toolkit (~125 ms); only the interactive prompts below need it,
# so presence is checked here and the import itself is deferred to `_questionary()`.
if importlib.util.find_spec("questionary") is None:
    _missing_deps.append("questionary")
# rich costs ~25 ms to import, so it loads on first use; presence is all that is checked here.
if importlib.util.find_spec("rich") is None:
    _missing_deps.append("rich")

if _missing_deps:
    raise click.ClickException(
        f"Missing required dependencies: {', '.join(_missing_deps)}.\n"
        "Reinstall aether-vault to pick them up:\n"
        "  pip install --upgrade aether-vault   (if installed from PyPI)\n"
        "  pip install -e .                     (if installed from source)"
    )



class _LazyConsole:
    """A rich Console that is built the first time something draws with it."""

    _real = None

    def __getattr__(self, name: str):
        if self._real is None:
            from rich.console import Console

            type(self)._real = Console()
        return getattr(self._real, name)


console = _LazyConsole()

_STATUS_STYLE = {
    "info": ("cyan", "[INFO]"),
    "success": ("green", "[OK]"),
    "error": ("red", "[ERROR]"),
    "warn": ("yellow", "[WARN]"),
}

# Shell banner kept from the legacy mark (development/brand/legacy/logo-legacy.png), deliberately unchanged by the logo refresh: a graphite wireframe "A"
# pierced by a copper dash-bolt, above the signature rule with the ▲ glyph, the spaced
# wordmark, and the tagline — all inside a rounded, dim-copper frame. Colors are TrueColor
# RGB via rich markup so they degrade gracefully on legacy consoles.
_COPPER = "rgb(230,140,60)"
_COPPER_DIM = "rgb(150,95,35)"
_EDGE = "rgb(170,170,175)"
_WORDMARK = "bold white"


def _render_logo_art() -> list[str]:
    """The art lines with rich color markup applied per stroke group."""
    C, CD, E = _COPPER, _COPPER_DIM, _EDGE
    g_open, _g_close = f"[{_EDGE}]", "[/]"
    c_open, _c_close = f"[{C}]", "[/]"
    cd_open, _cd_close = f"[{CD}]", "[/]"
    return [
        "",
        f"        {g_open}╱╲[/]",
        f"       {g_open}╱  ╲[/]"
        + " " * 24
        + f"{c_open}━━━━━━[/]{cd_open}╸[/]",
        f"      {g_open}╱ [/]{c_open}━╸[/]{g_open} ╲[/]"
        + " " * 16
        + f"{c_open}━━━━[/]{cd_open}╯[/]",
        f"     {g_open}╱ [/]{c_open}━━━╸[/]{g_open} ╲[/]"
        + " " * 9
        + f"{c_open}━━[/]{cd_open}╯[/]",
        f"     {g_open}╱__╱  ╲__╲╱[/]"
        + " " * 4
        + f"{cd_open}━━╯[/]",
        "",
        f"     {c_open}━━━━━━━━[/]  [{E}]▲[/]  {c_open}━━━━━━━━[/]",
    ]


def print_banner(title: str, subtitle: str | None = None) -> None:
    """Render the framed shell banner: beveled-mark art + signature rule + spaced
    wordmark + tagline, inside a rounded dim-copper panel with the package version in
    the top-right corner (auto-derived from the build metadata).

    `title` is letter-spaced into the wordmark line; `subtitle` becomes the dim tagline
    beneath it (omitted entirely when None).
    """
    from rich import box
    from rich.console import Group
    from rich.panel import Panel
    from rich.text import Text

    art = Group(*[Text.from_markup(line) for line in _render_logo_art()])
    wordmark_text = " ".join(list((title or "Aether-Vault").upper()))
    wordmark = Text.from_markup(f"  ⬡  [{_WORDMARK}]{wordmark_text}[/]")
    body = Group(
        art,
        Text(""),
        wordmark,
        Text.from_markup(f"   [dim]{subtitle}[/]" if subtitle else ""),
    )

    console.print()
    console.print(
        Panel(
            body,
            box=box.ROUNDED,
            border_style=f"dim {_COPPER_DIM}",
            title=f"[dim]v{_get_version()}[/]",
            title_align="right",
            padding=(0, 2),
        )
    )


def print_step(msg: str, status: str = "info") -> None:
    """Standardized status line: bracketed tag + color, matching `av doctor`'s existing
    [OK]/[WARN] convention so the whole CLI reads consistently."""
    color, tag = _STATUS_STYLE.get(status, _STATUS_STYLE["info"])
    click.secho(f"{tag} {msg}", fg=color)


def _questionary():
    import questionary

    return questionary


def confirm(question: str) -> bool | None:
    return _questionary().confirm(question, default=False).ask()


def select_protection_mode() -> str:
    """Prompt the user to choose Anonymous or Protected (the shared-secret access token).
    Returns "anonymous" or "protected"."""
    questionary = _questionary()
    anon_choice = questionary.Choice("Anonymous — no access token, anyone reachable can use it", value="anonymous")
    try:
        choice = _ask_protection(questionary, anon_choice)
    except Exception:  # isatty() can be true with no console to draw on (Windows NUL, some terminals)
        choice = None
    return choice or "anonymous"


def _ask_protection(questionary, anon_choice):
    return questionary.select(
        "Run this registry anonymously, or protect it with an access token?",
        choices=[
            anon_choice,
            questionary.Choice("Protected — requires an access token for every action", value="protected"),
        ],
        default=anon_choice,
        instruction="",
    ).ask()


def select_token_source() -> str:
    """Once "Protected" is chosen, asks whether this is a fresh registry (generate a token) or
    joining one a teammate already protected (enter their existing token). Returns "generate"
    or "existing"."""
    questionary = _questionary()
    generate_choice = questionary.Choice(
        "Generate a new token — I'm setting up this registry for the first time", value="generate"
    )
    choice = questionary.select(
        "Is this a new registry, or are you joining one someone else already protected?",
        choices=[
            generate_choice,
            questionary.Choice("Enter an existing token — I'm joining a registry a teammate set up", value="existing"),
        ],
        default=generate_choice,
        instruction="",
    ).ask()
    if choice is None:
        return "generate"
    return choice


def prompt_for_existing_token() -> str | None:
    """Prompts for a token value when joining an already-protected registry. Returns None on
    empty input/Ctrl+C — callers must treat that as "no token entered", never silently store
    an empty string (which is indistinguishable from "no token configured" downstream)."""
    questionary = _questionary()
    token = questionary.password("Access token:").ask()
    return token or None


def is_interactive() -> bool:
    """True only when both stdin and stdout are a real terminal.

    questionary/prompt_toolkit hang (or raise) when stdin isn't a TTY — e.g. under
    `CliRunner.invoke()` in tests, or piped/CI invocations. Callers use this to decide
    whether to prompt at all.
    """
    return sys.stdin.isatty() and sys.stdout.isatty()


def can_ask() -> bool:
    """True when a person can answer. Windows calls NUL a terminal, so only a real console counts there."""
    if not sys.stdin.isatty():
        return False
    if os.name != "nt":
        return True
    try:
        import ctypes
        import msvcrt

        mode = ctypes.c_ulong()
        handle = msvcrt.get_osfhandle(sys.stdin.fileno())
        return bool(ctypes.windll.kernel32.GetConsoleMode(ctypes.c_void_p(handle), ctypes.byref(mode)))
    except (OSError, ValueError, AttributeError):  # no descriptor behind it: a stand-in that says it is a terminal
        return True
