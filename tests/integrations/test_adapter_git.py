"""A real repository made with real `git`: branches, a merge, tags, notes, LFS pointers, a submodule entry."""
import hashlib
import shutil
import os
import subprocess
import sys

import pytest

from av_integrations import adapters
from av_integrations.adapters.git import GitSource
from av_plugin_sdk.errors import Damaged, NotFound, Unsupported
from av_plugin_sdk.testing import SourceConformance
from av_plugin_sdk.types import FileItem, Scope
from golden_case import Golden

pytestmark = pytest.mark.skipif(not shutil.which("git"), reason="git is not installed")

BIG = b"real weights " * 1000
OID = hashlib.sha256(BIG).hexdigest()
POINTER = f"version https://git-lfs.github.com/spec/v1\noid sha256:{OID}\nsize {len(BIG)}\n".encode()


def git(root, *args, env=None):
    base = {"GIT_AUTHOR_NAME": "Ada", "GIT_AUTHOR_EMAIL": "ada@example.invalid", "GIT_COMMITTER_NAME": "Bo",
            "GIT_COMMITTER_EMAIL": "bo@example.invalid", "GIT_AUTHOR_DATE": "2021-03-04T05:06:07+02:00",
            "GIT_COMMITTER_DATE": "2021-03-04T05:06:07+02:00"}
    done = subprocess.run(["git", "-C", str(root), "-c", "init.defaultBranch=main", "-c", "core.autocrlf=false", *args],
                          capture_output=True, text=True, env={**os.environ, **base, **(env or {})})
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


def write(root, name, data):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def commit(root, message):
    git(root, "add", "-A")
    git(root, "commit", "-m", message)
    return git(root, "rev-parse", "HEAD")


def make(root):
    root.mkdir()
    git(root, "init", "-q")
    write(root, "a.txt", b"one\n")
    write(root, "weights.bin", POINTER)
    write(root, "run.sh", b"#!/bin/sh\n")
    git(root, "add", "-A")
    os.chmod(root / "run.sh", 0o755)
    git(root, "update-index", "--chmod=+x", "run.sh")
    git(root, "commit", "-m", "start\n\nwith a body")
    first = git(root, "rev-parse", "HEAD")
    git(root, "tag", "v1")
    git(root, "notes", "add", "-m", "a note", first)
    git(root, "switch", "-q", "-c", "feature/x")
    write(root, "b.txt", b"two\n")
    side = commit(root, "side")
    git(root, "switch", "-q", "main")
    write(root, "c.txt", b"three\n")
    main = commit(root, "main work")
    git(root, "merge", "-q", "--no-ff", "-m", "join", "feature/x")
    merge = git(root, "rev-parse", "HEAD")
    git(root, "tag", "-a", "v2", "-m", "second")
    write(root / ".git", f"lfs/objects/{OID[:2]}/{OID[2:4]}/{OID}", BIG)
    return {"first": first, "side": side, "main": main, "merge": merge}


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "git"
    return root, make(root)


class TestConformance(Golden, SourceConformance):
    @pytest.fixture(autouse=True)
    def _sample(self, repo):
        self.repo = repo[0]

    def make_source(self, context):
        return GitSource(context)

    def location(self):
        return str(self.repo)


def source(root):
    found = GitSource()
    found.inspect(str(root), Scope())
    return found


def test_history_keeps_its_shape(repo):
    root, ids = repo
    revisions = {r.id: r for r in source(root).revisions(Scope())}
    merge = revisions[ids["merge"]]
    assert set(merge.parents) == {ids["main"], ids["side"]} and merge.refs == ("heads/main", "tags/v2")
    first = revisions[ids["first"]]
    assert first.author.name == "Ada" and first.committer.name == "Bo" and first.time == "2021-03-04T05:06:07+02:00"
    assert first.message == "start\n\nwith a body" and first.extra["notes"] == "a note" and first.refs == ("tags/v1",)
    assert revisions[ids["side"]].refs == ("heads/feature/x",)


def test_files_with_lfs_content_and_modes(repo):
    root, ids = repo
    found = source(root)
    files = {item.path: item for item in found.files(ids["merge"])}
    assert set(files) == {"a.txt", "b.txt", "c.txt", "run.sh", "weights.bin"}
    weights = files["weights.bin"]
    assert weights.size == len(BIG) and weights.hashes == {"sha256": OID}
    with found.open(weights, 5) as data:
        assert data.read() == BIG[5:]
    assert files["run.sh"].mode == "exec"
    with found.open(files["a.txt"], 100) as data:
        assert data.read() == b""


def test_inspect_counts_and_warns(repo):
    root, ids = repo
    seen = source(root).inspect(str(root), Scope())
    assert seen.revisions == 4 and set(seen.refs) == {"heads/main", "heads/feature/x", "tags/v1", "tags/v2"}
    assert seen.files == 5 and seen.warnings == ()
    (root / ".git" / "lfs" / "objects" / OID[:2] / OID[2:4] / OID).unlink()
    (root / ".git" / "shallow").write_text("", encoding="utf-8")
    seen = source(root).inspect(str(root), Scope())
    assert [w.code for w in seen.warnings] == ["shallow", "lfs-missing"]
    found = source(root)
    item = next(i for i in found.files(ids["merge"]) if i.path == "weights.bin")
    with pytest.raises(NotFound, match="LFS"):
        found.open(item)


def test_a_submodule_is_referenced_and_a_link_left_out(repo):
    root, ids = repo
    write(root, ".gitmodules", b'[submodule "lib"]\n\tpath = lib\n\turl = https://example.invalid/lib.git\n')
    git(root, "update-index", "--add", "--cacheinfo", f"160000,{ids['first']},lib")
    git(root, "update-index", "--add", "--cacheinfo", f"160000,{ids['side']},other")
    blob = git(root, "hash-object", "-w", str(root / "a.txt"))
    git(root, "update-index", "--add", "--cacheinfo", f"120000,{blob},link")
    git(root, "add", ".gitmodules")
    git(root, "commit", "-m", "sub")
    tip = git(root, "rev-parse", "HEAD")
    found = source(root)
    files = {item.path: item for item in found.files(tip)}
    assert "link" not in files
    assert files["lib"].reference == f"git+https://example.invalid/lib.git@{ids['first']}"
    assert files["other"].reference == f"git+@{ids['side']}"
    with pytest.raises(Unsupported):
        found.open(files["lib"])
    assert "submodule" in [w.code for w in found.inspect(str(root), Scope()).warnings]


def test_a_signature_and_resume(repo):
    root, ids = repo
    raw = git(root, "cat-file", "commit", ids["merge"])
    header, _, message = raw.partition("\n\n")
    signed = header + "\ngpgsig -----BEGIN PGP SIGNATURE-----\n abc\n -----END PGP SIGNATURE-----\n\n" + message + "\n"
    path = root / "signed"
    path.write_bytes(signed.encode())
    new = git(root, "hash-object", "-w", "-t", "commit", str(path))
    git(root, "update-ref", "refs/heads/signed", new)
    path.unlink()
    revisions = list(source(root).revisions(Scope()))
    assert next(r for r in revisions if r.id == new).extra["signature"].startswith("-----BEGIN PGP")
    since = list(source(root).revisions(Scope(since="2030-01-01")))
    assert since == []


def test_bare_repositories_and_what_is_not_one(repo, tmp_path):
    root, _ = repo
    bare = tmp_path / "bare.git"
    git(tmp_path, "clone", "-q", "--bare", str(root), str(bare))
    assert adapters.detect(str(bare))[0] == "git"
    assert adapters.detect(str(root))[0] == "git"
    assert GitSource().detect(str(tmp_path / "none")) is None
    plain = tmp_path / "plain"
    plain.mkdir()
    assert GitSource().detect(str(plain)) is None
    (plain / ".git").write_text("gitdir: nowhere\n", encoding="utf-8")
    assert GitSource().detect(str(plain)) is None
    with pytest.raises(NotFound):
        GitSource().inspect(str(plain), Scope())
    empty = tmp_path / "empty"
    empty.mkdir()
    git(empty, "init", "-q")
    assert list(source(empty).revisions(Scope())) == []


def test_damage_is_an_error_never_a_short_file(repo):
    root, ids = repo
    found = source(root)
    with pytest.raises(Damaged):
        list(found.files("0" * 40))
    with pytest.raises(Damaged):
        list(found._batch(["0" * 40]))
    with pytest.raises(Damaged):
        found.open(FileItem("x", 1, key="git:" + "0" * 40)).read()


def test_without_git_it_says_so(repo, monkeypatch):
    found = source(repo[0])
    monkeypatch.setattr(shutil, "which", lambda name: None)
    with pytest.raises(Unsupported, match="not installed"):
        found._git("version")
    assert GitSource().detect(str(repo[0])) is None


def test_closing_twice_and_a_ref_to_something_else(repo, monkeypatch):
    root, ids = repo
    found = source(root)
    monkeypatch.setattr(sys.modules[type(found).__module__], "_IN_MEMORY", -1)  # a large file is streamed
    stream = found.open(next(i for i in found.files(ids["merge"]) if i.path == "a.txt"))
    stream.close()
    stream.raw.close()
    tree = git(root, "rev-parse", "HEAD^{tree}")
    git(root, "tag", "of-a-tree", tree)
    assert "tags/of-a-tree" not in found.inspect(str(root), Scope()).refs


def test_reading_objects_one_after_the_other(repo, monkeypatch):
    root, ids = repo
    found = source(root)
    module = sys.modules[type(found).__module__]
    (root / "deep" / "down").mkdir(parents=True)
    (root / "deep" / "down" / "file").write_bytes(b"x")
    git(root, "add", "deep")
    git(root, "commit", "-m", "folders")
    head = git(root, "rev-parse", "HEAD")
    listed = [i.path for i in found.files(head)]
    assert listed == git(root, "ls-tree", "-r", "--name-only", head).splitlines()  # Git's own order
    assert "deep/down/file" in listed
    monkeypatch.setattr(module, "_KEPT_ENTRIES", 0)  # only the folder in hand is kept
    found._forget()
    assert [i.path for i in found.files(head)] == listed
    with pytest.raises(Damaged, match="is missing"):
        found._reader("--batch").ask("0" * 40, True)
    with pytest.raises(Damaged, match="not a folder"):
        found._tree(ids["merge"])
    with pytest.raises(Damaged, match="git rev-list failed"):
        found._git("rev-list", "no-such-thing")
    monkeypatch.setattr(module, "_IN_MEMORY", -1)
    item = next(i for i in found.files(ids["merge"]) if i.path == "a.txt")
    with found.open(item) as whole:
        content = whole.read()
    with found.open(item, 2) as rest:
        assert rest.read() == content[2:]
    with found.open(item, len(content) + 5) as nothing:
        assert nothing.read() == b""
    found.close()


def test_a_git_that_stops_in_the_middle(repo):
    root, _ids = repo
    found = source(root)
    module = sys.modules[type(found).__module__]
    broken = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdout.write('abc blob 9\\nxx')"],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    reader = module._CatFile([sys.executable, "-c", "pass"], None)
    reader.close()
    reader.process = broken
    with pytest.raises(Damaged, match="could not read"):
        reader.ask("abc", True)
    reader.close()
    gone = module._CatFile([sys.executable, "-c", "pass"], None)
    gone.process.wait()  # asking a git that has already ended
    with pytest.raises(Damaged, match="could not read"):
        gone.ask("a" * 100_000, True)
    gone.close()
    failing = subprocess.Popen([sys.executable, "-c", "raise SystemExit(1)"], stdout=subprocess.PIPE)
    with pytest.raises(Damaged, match="could not read"):
        module._Pipe(failing).readinto(bytearray(4))


def test_a_pointer_with_git_lfs_s_old_first_line_is_followed(repo):
    root, _ = repo
    write(root, "old.bin", POINTER.replace(b"git-lfs.github.com", b"hawser.github.com"))
    tip = commit(root, "an old pointer")
    found = source(root)
    item = next(i for i in found.files(tip) if i.path == "old.bin")
    assert item.size == len(BIG) and found.open(item).read() == BIG
