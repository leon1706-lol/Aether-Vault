"""Who may mount so that containers can read."""
from __future__ import annotations

from av_driver.fs.adapters.linux import may_share


def test_root_always_and_others_only_when_the_system_allows_it(tmp_path):
    conf = tmp_path / "fuse.conf"
    assert may_share(0, str(conf))
    assert not may_share(1000, str(conf))
    conf.write_text("# user_allow_other\nmount_max = 100\n", encoding="utf-8")
    assert not may_share(1000, str(conf))
    conf.write_text("mount_max = 100\nuser_allow_other\n", encoding="utf-8")
    assert may_share(1000, str(conf))
