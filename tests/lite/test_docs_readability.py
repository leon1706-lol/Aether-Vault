"""The AV Lite pages stay easy to read, stay inside AV Lite, and every guide that needs AV Main says so."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from python.av_engine import editions

ROOT = Path(__file__).resolve().parents[2]
PAGES = sorted((ROOT / "docs" / "lite").glob("*.md"))
NAMES = ["commands", "first-repository", "index", "installation", "limitations", "remotes", "upgrade-to-main"]
MAIN_GUIDES = ("runs-and-lineage", "policies-and-promotion", "research-toolkit", "aero-tutorial", "physics-tutorial",
               "math-tutorial", "quant-tutorial", "plugins", "teamwork", "license-keys", "plans-and-trial")


def prose(text: str) -> list[str]:
    """Sentences outside code blocks, tables and headings."""
    text = re.sub(r"```.*?```", "", text, flags=re.S)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text).replace("`", "").replace("*", "")
    blocks = []
    for block in re.split(r"\n\s*\n|\n(?=- )", text):
        lines = [line for line in block.splitlines() if line.strip() and not line.lstrip().startswith(("#", "|"))]
        if lines:
            blocks.append(re.sub(r"^- ", "", " ".join(line.strip() for line in lines)))
    return [s.strip() for block in blocks for s in re.split(r"(?<=[.!?:])\s+", block) if re.search(r"[a-zA-Z]", s)]


def syllables(word: str) -> int:
    word = word.lower()
    count = len(re.findall(r"[aeiouy]+", word))
    if word.endswith("e") and not word.endswith("le") and count > 1:
        count -= 1
    return max(count, 1)


def test_the_seven_pages_exist_and_are_in_the_navigation():
    assert [p.stem for p in PAGES] == NAMES
    nav = (ROOT / "mkdocs.yml").read_text(encoding="utf-8")
    assert all(f"lite/{name}.md" in nav for name in NAMES)


@pytest.mark.parametrize("page", PAGES, ids=lambda p: p.stem)
def test_page_reads_easily(page):
    sentences = prose(page.read_text(encoding="utf-8"))
    words = [w for s in sentences for w in re.findall(r"[A-Za-z][A-Za-z'-]*", s)]
    per_sentence = len(words) / len(sentences)
    ease = 206.835 - 1.015 * per_sentence - 84.6 * sum(map(syllables, words)) / len(words)
    assert per_sentence <= 22 and ease >= 50, (round(per_sentence, 1), round(ease, 1))


@pytest.mark.parametrize("page", PAGES, ids=lambda p: p.stem)
def test_page_uses_only_lite_commands(page):
    if page.stem in ("limitations", "upgrade-to-main"):
        return
    text = page.read_text(encoding="utf-8")
    assert not [g for g in MAIN_GUIDES if f"guide/{g}.md" in text]
    for block in re.findall(r"```(?:bash)?\n(.*?)```", text, re.S):
        for words in re.findall(r"^av(?: --output json)? (\S+)(?: (\S+))?", block, re.M):
            names = [w for w in words if w and not w.startswith("-")]
            assert not names or editions.is_lite_command(*names), words


def test_key_words_are_explained_on_the_first_page():
    text = (ROOT / "docs" / "lite" / "index.md").read_text(encoding="utf-8")
    table = text.split("## Five words to know")[1].split("\n## ")[0]
    assert all(f"| {term} |" in table for term in ("Commit", "Object", "Checkpoint", "Layer", "Remote"))


@pytest.mark.parametrize("guide", MAIN_GUIDES)
def test_a_main_guide_says_it_needs_av_main(guide):
    assert '!!! info "AV Main"' in (ROOT / "docs" / "guide" / f"{guide}.md").read_text(encoding="utf-8")


def test_the_edition_names_are_written_one_way():
    wrong = re.compile(r"aether lite|lite edition(?!s)|av-lite(?!\))", re.I)
    files = [ROOT / "README.md", *PAGES, *(ROOT / "website" / "templates").glob("*.html"),
             *(ROOT / "examples" / "lite").glob("*.md")]
    found = {f.name: wrong.findall(f.read_text(encoding="utf-8")) for f in files}
    assert not {name: hits for name, hits in found.items() if hits}
