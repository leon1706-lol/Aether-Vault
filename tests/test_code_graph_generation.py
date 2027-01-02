"""End-to-end generation of the Obsidian code graph from a tiny package."""
from pathlib import Path

from python.av_areas.system.service import graph


def build(tmp_path):
    root = tmp_path / "repo"
    (root / "pkg").mkdir(parents=True)
    (root / "venv").mkdir()
    (root / "venv" / "skip.py").write_text("def hidden(): pass\n")
    (root / "pkg" / "__init__.py").write_text("def boot():\n    '''start'''\n    return helper.run()\n")
    (root / "pkg" / "helper.py").write_text(
        "import os as operating\nimport json\nfrom collections import OrderedDict as OD\nfrom . import sibling\n\n"
        "def run():\n    return operating.getcwd(), json.dumps({}), OD(), unknown_call()\n\n"
        "class Box:\n    def open(self):\n        return self.close()\n    def close(self):\n        return helper.run()\n\n"
        "async def later():\n    return run()\n")
    (root / "pkg" / "broken.py").write_text("def nope(:\n")
    (root / "README.md").write_text("x")
    return root


def test_generates_module_function_folder_and_external_notes(tmp_path):
    root = build(tmp_path)
    vault = tmp_path / "vault"
    vault.mkdir()
    graph.generate_full_graph(root, vault)
    module = (vault / "code" / "pkg" / "helper.py.md").read_text()
    assert "Functions:" in module and "run" in module
    function = next((vault / "code" / "pkg").glob("*helper.py__run.md")).read_text()
    assert "# Function: run" in function and "Defined at: line" in function
    assert any((vault / "code" / "external").glob("*.md"))
    folders = list((vault / "code" / "folders").glob("*.md"))
    assert folders and "Contents:" in folders[0].read_text()
    boot = next((vault / "code" / "pkg").glob("*__init__.py__boot.md")).read_text()
    assert "Docstring" in boot and "start" in boot
    assert "- [" in (vault / "Project-Map.md").read_text()
    assert not (vault / "code" / "venv").exists()


def test_folder_note_is_extended_not_duplicated(tmp_path):
    vault = tmp_path / "v"
    (vault / "code" / "folders").mkdir(parents=True)
    note = vault / "code" / "folders" / "pkg.md"
    note.write_text("# Folder: pkg\n")
    graph.write_module_note(vault, Path("pkg/__init__.py"), [("f", 1, None)])
    text = note.read_text()
    assert "Contents:" in text and text.count("[[") == 1
    graph.write_module_note(vault, Path("pkg/__init__.py"), [("f", 1, None)])
    assert note.read_text() == text


def test_helpers(tmp_path):
    assert graph.is_ignored(Path("a/venv/b.py")) and not graph.is_ignored(Path("a/b.py"))
    assert graph.read_source(tmp_path / "missing.py") == ""
    f = tmp_path / "t.md"
    assert graph.make_wiki_link(tmp_path / "a" / "x.md", f) == "../t"


def test_link_outside_the_source_tree_uses_relpath(tmp_path, monkeypatch):
    class Odd(type(tmp_path)):
        def relative_to(self, *a, **k):
            raise ValueError("outside")

    link = graph.make_wiki_link(Odd(tmp_path / "a" / "x.md"), tmp_path / "t.md")
    assert link.endswith("t") and ".." in link
