

def test_a_migration_worker_needs_av_main():
    from av_engine import editions

    assert not editions.is_lite_command("migrate", "worker") and editions.is_lite_command("migrate", "run")


def test_the_lite_page_lists_every_lite_command():
    import re
    from pathlib import Path

    from av_engine import editions

    page = (Path(__file__).resolve().parents[1] / "docs" / "lite" / "commands.md").read_text(encoding="utf-8")
    missing = editions.LITE_COMMANDS - set(re.findall(r"^\| `av ([a-z0-9-]+)` \|", page, re.M))
    assert not missing, f"docs/lite/commands.md lacks {sorted(missing)}"
