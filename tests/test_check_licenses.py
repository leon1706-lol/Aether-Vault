"""scripts/check_licenses.py: GPL and AGPL must not get into what is shipped."""
import importlib.metadata
import importlib.util
import json
from email.message import Message
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("check_licenses", ROOT / "scripts" / "check_licenses.py")
checks = importlib.util.module_from_spec(spec)
spec.loader.exec_module(checks)


@pytest.mark.parametrize("expression,bad", [
    ("MIT", False), ("LGPL-3.0", False), ("", False), ("MIT OR GPL-2.0", False), ("(MIT OR Apache-2.0)", False),
    ("GPL-3.0-only", True), ("AGPL-3.0", True), ("GNU General Public License v3 (GPLv3)", True),
    ("GNU Affero General Public License v3", True), ("GNU Lesser General Public License v3 (LGPLv3)", False),
    ("GPL-2.0 OR GPL-3.0", True),
])
def test_which_licenses_are_refused(expression, bad):
    assert checks.is_copyleft(expression) is bad


def dist(requires=(), **meta):
    message = Message()
    for key, value in meta.items():
        for item in value if isinstance(value, list) else [value]:
            message[key.replace("_", "-")] = item
    return SimpleNamespace(metadata=message, requires=list(requires))


def test_the_license_is_read_from_the_best_field():
    assert checks.python_license(dist(License_Expression="MIT", License="GPL")) == "MIT"
    assert checks.python_license(dist(Classifier=["License :: OSI Approved :: MIT License", "Topic :: x"])) == "MIT License"
    assert checks.python_license(dist(License="Apache 2.0")) == "Apache 2.0"
    assert checks.python_license(dist(License="a long text\nthat mentions the GPL")) == ""


def test_the_closure_follows_shipped_extras_only():
    installed = {
        "aether-vault": dist(["a>=1", "b; extra == 'ask'", "c; extra == 'lightning'", "gone; sys_platform == 'x'"]),
        "a": dist(["d[more]", "aether-vault"], License="MIT"),
        "b": dist(License="GPL-3.0"),
        "c": dist(License="GPL-3.0"),
        "d": dist(["e; extra == 'more'"], License="MIT"),
        "e": dist(License="AGPL-3.0"),
    }

    def find(name):
        if name not in installed:
            raise importlib.metadata.PackageNotFoundError(name)
        return installed[name]

    assert checks.python_problems(find=find) == ["python: b (GPL-3.0)", "python: e (AGPL-3.0)"]


def test_npm_development_packages_do_not_count(tmp_path):
    lock = tmp_path / "package-lock.json"
    lock.write_text(json.dumps({"packages": {
        "": {"license": "GPL-3.0"}, "node_modules/a": {"license": "GPL-3.0"},
        "node_modules/x/node_modules/b": {"license": "MIT"}, "node_modules/c": {"license": "AGPL-3.0", "dev": True},
    }}), encoding="utf-8")
    assert checks.npm_problems(lock) == ["npm: a (GPL-3.0)"]


def test_cargo_and_the_exit_code(monkeypatch, capsys):
    answer = SimpleNamespace(stdout=json.dumps({"packages": [{"name": "k", "license": "GPL-3.0"},
                                                             {"name": "m", "license": None}]}))
    assert checks.cargo_problems(Path("Cargo.toml"), run=lambda *a, **k: answer) == ["cargo: k (GPL-3.0)"]
    monkeypatch.setattr(checks, "python_problems", lambda: [])
    monkeypatch.setattr(checks, "npm_problems", lambda lock: [])
    assert checks.main([]) == 0
    monkeypatch.setattr(checks.shutil, "which", lambda name: None)
    assert checks.main(["--cargo"]) == 1
    monkeypatch.setattr(checks.shutil, "which", lambda name: name)
    monkeypatch.setattr(checks, "cargo_problems", lambda manifest: ["cargo: k (GPL-3.0)"])
    assert checks.main(["--cargo"]) == 1
    assert "1 problem(s)" in capsys.readouterr().out


def test_what_is_shipped_today_is_clean():
    assert checks.python_problems() == []
    assert checks.npm_problems(ROOT / "webui" / "package-lock.json") == []


def test_only_the_kernel_module_folder_may_declare_the_gpl(tmp_path):
    # REUSE-IgnoreStart
    header = "/* SPDX-License-Identifier: GPL-2.0-only */\n"
    for name, text in (("packaging/aether-vault-kmod/src/a.c", header), ("src/b.c", header),
                       ("src/c.c", "// SPDX-License-Identifier: GPL-2.0-only OR MIT\n")):
    # REUSE-IgnoreEnd
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    files = ["packaging/aether-vault-kmod/src/a.c", "src/b.c", "src/c.c", "src/missing.c"]
    assert checks.source_problems(tmp_path, files) == [
        "source: src/b.c declares GPL-2.0-only outside packaging/aether-vault-kmod/"]
    assert checks.source_problems() == []
