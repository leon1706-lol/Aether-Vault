"""README badge block: three centered rows, one style, every badge backed by something real."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
README = (ROOT / "README.md").read_text(encoding="utf-8")
HEAD = README.split("Aether-Vault is not git for big files.")[0]


def _rows():
    return [r for r in re.findall(r'<p align="center">\n(.*?)</p>', HEAD, re.S) if "<img" in r]


def test_exactly_three_badge_rows():
    assert len(_rows()) == 3


def test_every_badge_uses_the_house_style():
    for img in re.findall(r'<img src="([^"]+)"', "".join(_rows())):
        if "badge.svg" in img:  # GitHub's own workflow badges have no style parameter
            continue
        assert "style=flat-square" in img and "labelColor=1A1A1A" in img, img


def test_endpoint_badges_point_at_files_the_badge_scripts_write():
    for name in ("tests.json", "coverage.json"):
        assert f"badges%2F{name}" in README
    assert "def " in (ROOT / "scripts" / "test_badge.py").read_text(encoding="utf-8")
    assert (ROOT / ".github" / "workflows" / "pages.yml").read_text(encoding="utf-8").count("badges") >= 1


def test_workflow_badges_name_real_workflows():
    for wf in re.findall(r"actions/workflows/([\w.-]+)/badge\.svg", README):
        assert (ROOT / ".github" / "workflows" / wf).is_file(), wf


def test_workflow_badges_track_the_default_branch():
    assert "branch=main" not in README  # this repository's default branch is master
    assert "badge.svg?branch=master" in README


def test_best_practices_badge_is_a_comment_until_an_id_exists():
    match = re.search(r"<!-- AV:BESTPRACTICES (\S+) -->|bestpractices\.dev/projects/(\d+)/badge", README)
    assert match, "the OpenSSF Best Practices placeholder is missing"
    assert match.group(1) == "<ID>" or match.group(2), "must be the <ID> placeholder comment or a numeric project id"


def test_docs_and_proof_badges_link_somewhere_real():
    assert "leon1706-lol.github.io/Aether-Vault/" in README
    assert (ROOT / "formal" / "README.md").is_file()


def test_tech_row_includes_the_verification_stack():
    tech = _rows()[2]
    for name in ("Lean 4", "Hypothesis", "Material for MkDocs"):
        assert f'alt="{name}"' in tech
