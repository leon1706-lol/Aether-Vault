"""v1.3.0 (todo.md item 26): documentation rot becomes a test failure. Parses every fenced
`av ...` command out of `docs/*.md` and asserts the command path AND every flag it uses
actually exist in the live Click tree — a doc that references a renamed/removed
command or flag fails here instead of quietly going stale.
"""
import re
import shlex
from pathlib import Path

import click
import pytest

from python.av_cli.main import cli

REPO_ROOT = Path(__file__).resolve().parents[1]
DOCS_DIR = REPO_ROOT / "docs"

# Matches a fenced code block (```bash, ```, etc.) and captures its body.
_FENCE_RE = re.compile(r"```[a-zA-Z]*\n(.*?)```", re.DOTALL)


def _doc_files():
    """docs/*.md, the root README and AGENTS.md, and every sub-README (generated/vendored
    trees are skipped)."""
    skip = {"node_modules", "venv", ".venv", ".git", ".av", "site", "build", "Aether-vault-Obsidian-Vault", "formal"}
    files = set(DOCS_DIR.rglob("*.md"))
    files.add(REPO_ROOT / "README.md")
    files.add(REPO_ROOT / "AGENTS.md")
    for path in REPO_ROOT.rglob("README.md"):
        if not skip & set(path.relative_to(REPO_ROOT).parts):
            files.add(path)
    # its commands are of the feature it builds; tests/test_docs_add_a_feature.py runs them
    files.discard(DOCS_DIR / "development" / "add-a-feature.md")
    return sorted(f for f in files if f.is_file())


_SLASH_RE = re.compile(r"^(av(?: [a-z][\w-]*)+?) ((?:[a-z][\w-]*/)+[a-z][\w-]*)(?=\s|$)(.*)$")


def _expand_slash(line: str) -> list[str]:
    """`av tenant create/list/show` -> one line per verb. Anything else passes through."""
    match = _SLASH_RE.match(line)
    if not match:
        return [line]
    head, verbs, tail = match.groups()
    return [f"{head} {verb}{tail}" for verb in verbs.split("/")]


def _logical_lines(block: str):
    """(offset, line): physical lines joined across trailing backslashes."""
    pending, start = "", 0
    for offset, raw in enumerate(block.splitlines()):
        line = raw.strip()
        if not pending:
            start = offset
        if line.endswith("\\"):
            pending += line[:-1].rstrip() + " "
            continue
        yield start, (pending + line).strip()
        pending = ""
    if pending:
        yield start, pending.strip()


def _is_synopsis(line: str) -> bool:
    """`[opt]`, `a|b` and `(x | y)` notation: usage synopses, not literal commands."""
    return any(c in line for c in "[]|(")


def _subtree_flags(cmd: click.Command) -> set[str]:
    flags = {opt for p in cmd.params if isinstance(p, click.Option) for opt in (*p.opts, *p.secondary_opts)}
    if isinstance(cmd, click.Group):
        for name in cmd.list_commands(None):
            sub = cmd.get_command(None, name)
            if sub is not None:
                flags |= _subtree_flags(sub)
    return flags


def _check_synopsis(doc: str, line_no: int, raw: str) -> None:
    """The head words must resolve; every flag must exist somewhere under the resolved command."""
    raw_words = [w for w in re.split(r"[\s\[\]()]+", raw) if w]
    words = [w for w in raw_words if w != "|"]
    cmd: click.Command = cli
    for position, word in enumerate(words[1:], start=1):
        if position + 1 < len(raw_words) and raw_words[raw_words.index(word) + 1] == "|":
            break  # `sweep list | show X | best X`: the alternatives are siblings, stay on the group
        if not re.fullmatch(r"[a-z][a-z0-9-]*(\|[a-z][a-z0-9-]*)*", word) or not isinstance(cmd, click.Group):
            break
        alternatives = word.split("|")
        subs = [cmd.get_command(None, alt) for alt in alternatives]
        assert all(subs), f"{doc}:{line_no}: unknown command in {word!r}: {raw!r}"
        cmd = subs[0]
        if len(alternatives) > 1:
            break
    known = _subtree_flags(cmd) | {"--help", "-h"}
    for flag in re.findall(r"(?<![\w-])(--?[A-Za-z][\w-]*)", raw):
        assert flag in known, f"{doc}:{line_no}: {flag!r} is not a flag under `av {cmd.name}`: {raw!r}"


def _iter_doc_commands():
    """Yields (doc_relpath, line_no, raw_line) for every line beginning with `av ` inside
    a fenced code block of every doc in `_doc_files()`; slash notation expands per verb."""
    for doc_path in _doc_files():
        text = doc_path.read_text(encoding="utf-8")
        label = doc_path.relative_to(REPO_ROOT).as_posix()
        for fence_match in _FENCE_RE.finditer(text):
            block = fence_match.group(1)
            block_start_line = text[: fence_match.start()].count(chr(10)) + 2  # first line inside the fence
            for offset, logical in _logical_lines(block):
                if logical.startswith("av "):
                    for expanded in _expand_slash(logical):
                        yield label, block_start_line + offset, expanded


ALL_DOC_COMMANDS = list(_iter_doc_commands())


def _strip_trailing_comment(line: str) -> str:
    """Removes a trailing `# ...` shell comment — careful not to treat a `#` inside a
    quoted string as a comment marker."""
    try:
        tokens = shlex.split(line, comments=True)
    except ValueError:
        return line
    return shlex.join(tokens)


def _find_click_option(cmd: click.Command, token: str) -> click.Option | None:
    """token is a bare flag like '--output' or '-m' (no '=value' suffix — callers strip
    that first). Matches against every declared alias (click.Option.opts includes both
    the long and short forms)."""
    for param in cmd.params:
        if isinstance(param, click.Option) and (token in param.opts or token in param.secondary_opts):
            return param
    return None


def _resolve(tokens: list[str]) -> tuple[click.Command, list[str]]:
    """tokens excludes the leading 'av'. Walks group-level options (e.g. `--output json`
    before the subcommand name), then subcommand names down the tree, and returns the
    resolved leaf command plus whatever tokens remain (its own args/flags)."""
    cmd: click.Command = cli
    i = 0
    while i < len(tokens) and tokens[i].startswith("-"):
        bare = tokens[i].split("=", 1)[0]
        opt = _find_click_option(cmd, bare)
        if opt is None:
            break  # not a recognized group-level option — leave it for the leaf command
        i += 1
        if not opt.is_flag and "=" not in tokens[i - 1]:
            i += 1  # this option takes a separate value token
    while i < len(tokens) and isinstance(cmd, click.Group):
        # get_command(), not `tokens[i] in cmd.commands` -- the top-level `cli` group lazily
        # imports each command module on first resolution (V1.5.0 perf work), so its
        # `.commands` dict is empty until something actually asks for a name. get_command()
        # is the one path that works identically whether a group is lazy (cli itself) or
        # eagerly populated (every nested group, e.g. `auth`/`env`/`registry`).
        next_cmd = cmd.get_command(None, tokens[i])
        if next_cmd is None:
            break
        cmd = next_cmd
        i += 1
    return cmd, tokens[i:]


@pytest.mark.parametrize("doc,line_no,raw", ALL_DOC_COMMANDS,
                         ids=[f"{d}:{n}" for d, n, _ in ALL_DOC_COMMANDS])
def test_documented_command_and_flags_exist_in_the_live_cli(doc, line_no, raw):
    if _is_synopsis(_strip_trailing_comment(raw)) or _is_synopsis(raw.split("#")[0]):
        _check_synopsis(doc, line_no, raw.split("#")[0].strip())
        return
    line = _strip_trailing_comment(raw)
    tokens = shlex.split(line)
    assert tokens and tokens[0] == "av", f"{doc}:{line_no}: expected to start with 'av', got: {raw!r}"

    leaf_cmd, remaining = _resolve(tokens[1:])
    # A Group is only wrong here if it can't be invoked bare -- some (av handoff, av
    # stash, the top-level `av`) declare invoke_without_command=True for exactly that.
    if getattr(leaf_cmd, "accepts_shorthand", False):
        known = _subtree_flags(leaf_cmd) | {"--help", "-h", *getattr(leaf_cmd, "shorthand_flags", ())}
        for token in remaining:
            if token.startswith("-"):
                assert token.split("=", 1)[0] in known, f"{doc}:{line_no}: {token!r} unknown for `av {leaf_cmd.name}`"
        return
    if isinstance(leaf_cmd, click.Group):
        assert leaf_cmd.invoke_without_command, (
            f"{doc}:{line_no}: {raw!r} resolves to a GROUP ({leaf_cmd.name}) that requires "
            "a subcommand — likely a typo'd or removed subcommand name"
        )

    if "--" in remaining:  # what follows belongs to the program the command starts
        remaining = remaining[:remaining.index("--")]
    for token in remaining:
        if not token.startswith("-") or token in ("--help", "-h"):
            continue  # a positional argument, an option's value, or click's built-in help
        bare = token.split("=", 1)[0]
        assert _find_click_option(leaf_cmd, bare) is not None, (
            f"{doc}:{line_no}: {bare!r} is not a recognized flag of `av "
            f"{' '.join(t for t in tokens[1:] if not t.startswith('-'))}` — {raw!r}"
        )


def test_at_least_one_command_was_found_in_each_doc_file():
    """Guards against the parser itself silently matching nothing (a fence-regex typo, a
    doc renamed out from under DOCS_DIR) for every doc that's actually a CLI-usage
    walkthrough — an empty result for one of those is itself a bug worth catching."""
    found_docs = {doc for doc, _, _ in ALL_DOC_COMMANDS}
    all_docs = {p.relative_to(REPO_ROOT).as_posix() for p in DOCS_DIR.rglob("*.md")}
    # Only the CLI walkthroughs are expected to have `av` examples; indexes, reference, policy
    # and included repo-root pages are not.
    walkthroughs = ("getting-started/", "guide/", "agents/for-agents", "agents/rsi-operator-guide", "operations/enterprise-operator-guide",
                    "operations/dr.md", "testing/testing.md")
    expected_with_commands = {d for d in all_docs if d.removeprefix("docs/").startswith(walkthroughs)} - {
        "docs/guide/avattributes.md", "docs/guide/concepts.md", "docs/guide/plugins.md"}
    missing = expected_with_commands - found_docs
    assert not missing, f"no `av` commands found in: {missing} — check the fence-parsing regex"


def test_slash_notation_expands_to_every_verb():
    assert _expand_slash("av tenant create/list/show --x") == [
        "av tenant create --x", "av tenant list --x", "av tenant show --x"]
    assert _expand_slash("av status") == ["av status"]
