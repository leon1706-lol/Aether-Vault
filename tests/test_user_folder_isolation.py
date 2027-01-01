"""No test may write into the real user folder, whichever name a module was imported by."""
import importlib


def test_both_module_names_point_into_the_fake_home(isolated_home):
    for name in ("av_engine.fsutil", "python.av_engine.fsutil"):
        assert importlib.import_module(name).USER_CONFIG_DIR == isolated_home / ".aether-vault", name
