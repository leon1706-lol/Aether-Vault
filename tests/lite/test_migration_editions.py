"""A project migrated in AV Lite needs no second import in AV Main, and going back to Lite rewrites nothing."""
from python.av_engine import editions
from python.av_areas.system.service.edition import store_setting

from .conftest import needs_main


def files(root):
    """Every commit, ref and stored object, with its bytes."""
    return {path.relative_to(root / ".av").as_posix(): path.read_bytes()
            for folder in ("commits", "refs", "objects") for path in (root / ".av" / folder).rglob("*") if path.is_file()}


@needs_main
def test_upgrade_and_downgrade_after_a_migration(tmp_path, monkeypatch, lite, av):
    project = tmp_path / "project-from-elsewhere"
    project.mkdir()
    (project / "model.bin").write_bytes(b"weights" * 100)
    monkeypatch.chdir(project)
    av("migrate", ".", "--yes")
    imported = files(project)
    assert any(b'"imported_from"' in data for name, data in imported.items() if name.startswith("commits/"))

    monkeypatch.delenv(editions.ENV_VAR)
    store_setting("lite")
    av("upgrade", "apply", "--yes")
    assert av.json("log")["ok"] and files(project) == imported

    store_setting("lite")
    assert editions.is_lite()
    av("fsck")
    assert files(project) == imported
    assert av.json("migrate", "history")["ok"]
