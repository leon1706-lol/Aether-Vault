"""The cheap `add` path: no `logging` or `concurrent.futures`, and the pool that replaced the latter."""
from __future__ import annotations

import logging
import os
import subprocess
import sys

import pytest

from python.av_cli import core, ui
from python.av_cli.cmd_staging import _ordered_map
from _engine_patch import patch_engine  # noqa: E402


def test_a_multi_file_add_imports_neither(tmp_path):
    (tmp_path / ".av").mkdir()
    for number in range(4):
        (tmp_path / f"{number}.txt").write_text(str(number))
    script = ("import sys; from av_cli.main import cli; cli(['add', '.'], standalone_mode=False); "
              "print([m for m in ('logging', 'concurrent.futures') if m in sys.modules])")
    out = subprocess.run([sys.executable, "-c", script], cwd=tmp_path, env=dict(os.environ), capture_output=True,
                         text=True, check=True)
    assert out.stdout.strip().splitlines()[-1] == "[]"


def test_ordered_map_keeps_order_and_raises_the_first_failure():
    assert list(_ordered_map(lambda n: n * 2, list(range(20)), 4)) == list(range(0, 40, 2))

    def fail_on_odd(n):
        if n % 2:
            raise ValueError(n)
        return n

    with pytest.raises(ValueError, match="1"):
        list(_ordered_map(fail_on_odd, list(range(8)), 3))


@pytest.mark.parametrize("silent,verbose,level", [(False, True, logging.DEBUG), (False, False, logging.INFO)])
def test_a_deferred_level_is_applied_on_first_use(monkeypatch, silent, verbose, level):
    patch_engine(monkeypatch, "_log_level", None)
    core.setup_logging(verbose, silent)
    assert core.logger.getEffectiveLevel() == level


def test_a_prompt_that_cannot_be_drawn_means_anonymous(monkeypatch):
    def no_console(*_):
        raise RuntimeError("no console screen buffer")

    monkeypatch.setattr(ui, "_ask_protection", no_console)
    assert ui.select_protection_mode() == "anonymous"
