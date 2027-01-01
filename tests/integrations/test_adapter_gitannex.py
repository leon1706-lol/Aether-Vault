"""git-annex content through the Git source: a repository laid out as git-annex writes it, and a real one made by
`git annex` when AV_TEST_ANNEX names it (the tool runs on Linux and macOS)."""
import hashlib
import os
import subprocess

import pytest

from av_integrations.adapters import gitannex
from av_engine.fsutil import long_path
from av_integrations.adapters.git import GitSource
from av_plugin_sdk.errors import NotFound
from av_plugin_sdk.types import Scope

ONE, TWO = b"one", b"two two"
KEY_ONE = f"SHA256E-s3--{hashlib.sha256(ONE).hexdigest()}.bin"
KEY_TWO = f"SHA256E-s7--{hashlib.sha256(TWO).hexdigest()}.bin"
WEB = "URL--https&c%%example.org%web.bin"
GONE = f"MD5E-s9-m1--{'a' * 32}.dat"


def git(repo, *args, data=None):
    return subprocess.run(["git", "-C", str(repo), *args], input=data, check=True, capture_output=True).stdout


def add(repo, path, content, mode="100644"):
    blob = git(repo, "hash-object", "-w", "--stdin", data=content).decode().strip()
    git(repo, "update-index", "--add", "--cacheinfo", f"{mode},{blob},{path}")


def switch(repo, branch):
    """HEAD and index only: nothing is written to the working tree."""
    git(repo, "symbolic-ref", "HEAD", f"refs/heads/{branch}")
    git(repo, "read-tree", "HEAD")


def commit(repo, message):
    git(repo, "-c", "user.name=a", "-c", "user.email=a@b", "commit", "-qm", message)


@pytest.fixture
def repo(tmp_path):
    repo = tmp_path / "r"
    subprocess.run(["git", "init", "-q", "-b", "git-annex", str(repo)], check=True, capture_output=True)
    add(repo, "aaa/bbb/" + WEB + ".log.web", b"1798s 0 https://old.example.org/x\n1799s 1 https://example.org/web.bin\n")
    add(repo, "uuid.log", b"u demo timestamp=1s\n")
    commit(repo, "annex")
    git(repo, "checkout", "-q", "--orphan", "main")
    git(repo, "read-tree", "--empty")
    add(repo, "a.bin", f".git/annex/objects/2w/j4/{KEY_ONE}/{KEY_ONE}".encode(), "120000")
    add(repo, "b.bin", f"/annex/objects/{KEY_TWO}\n".encode())
    add(repo, "web.bin", f".git/annex/objects/F7/vG/{WEB}/{WEB}".encode(), "120000")
    add(repo, "gone.dat", f"/annex/objects/{GONE}\n".encode())
    add(repo, "plain.lnk", b"elsewhere/file", "120000")
    add(repo, "notes.txt", b"/annex/objects/not a key at all")
    commit(repo, "files")
    for key, content in ((KEY_ONE, ONE), (KEY_TWO, TWO)):
        folder = long_path(repo / ".git" / "annex" / "objects" / "xx" / "yy" / key)
        folder.mkdir(parents=True)
        (folder / key).write_bytes(content)
    return repo


def files_of(source, repo):
    source.inspect(str(repo), Scope())
    main = [r for r in source.revisions(Scope()) if "heads/main" in r.refs][0]
    return {i.path: i for i in source.files(main.id)}


def test_annexed_files_become_their_content(repo):
    source = GitSource()
    files = files_of(source, repo)
    assert set(files) == {"a.bin", "b.bin", "web.bin", "gone.dat", "notes.txt"}
    for name, content in (("a.bin", ONE), ("b.bin", TWO)):
        assert files[name].size == len(content) and files[name].reference == ""
        assert files[name].hashes == {"sha256": hashlib.sha256(content).hexdigest()}
        assert source.open(files[name]).read() == content and source.open(files[name], 2).read() == content[2:]
    assert files["web.bin"].reference == "https://example.org/web.bin" and files["web.bin"].hashes == {}
    assert files["gone.dat"].reference == f"git-annex:{GONE}" and files["gone.dat"].size == 9
    assert files["gone.dat"].hashes == {"md5": "a" * 32}
    codes = sorted((w.code, w.item) for w in source.inspect(str(repo), Scope()).warnings)
    assert codes == [("annex-missing", "gone.dat"), ("annex-missing", "web.bin")]
    with pytest.raises(NotFound, match="annexed content"):
        source.open(files["gone.dat"])


def test_without_the_annex_branch(repo):
    git(repo, "branch", "-q", "-D", "git-annex")
    files = files_of(GitSource(), repo)
    assert files["web.bin"].reference == f"git-annex:{WEB}"


def test_keys():
    assert gitannex.key_of(b"/annex/objects/URL--https://example.org/web.bin\n", False) == WEB
    assert gitannex.key_of(b"../.git/annex/objects/x/y/junk", True) == ""
    assert gitannex.facts("SHA1-s2--" + "b" * 40) == ({"sha1": "b" * 40}, 2)
    assert gitannex.facts("WORM-s2-m5--name") == ({}, 2)
    assert gitannex.facts("SHA256E--not-hex.bin") == ({}, 0)


def test_a_log_without_a_present_address(repo):
    switch(repo, "git-annex")
    add(repo, "aaa/bbb/" + WEB + ".log.web", b"1798s 0 https://old.example.org/x\n")
    commit(repo, "gone")
    switch(repo, "main")
    assert files_of(GitSource(), repo)["web.bin"].reference == f"git-annex:{WEB}"


def test_a_repository_git_annex_made():
    where = os.environ.get("AV_TEST_ANNEX")
    if not where:
        pytest.skip("AV_TEST_ANNEX is not set")
    source = GitSource()
    files = files_of(source, where)
    assert source.open(files["a.bin"]).read() == ONE and source.open(files["b.bin"]).read() == TWO
    assert files["web.bin"].reference == "https://example.org/web.bin"
