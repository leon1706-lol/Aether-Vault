
from av_core import moved as _old_names

_old_names.install()  # the 1.16 module names still import
try:
    from av_core._version import __version__
except ImportError:  # pragma: no cover - only before setuptools-scm has generated _version.py
    # No build has run yet (e.g. a fresh editable install before setuptools-scm has
    # generated _version.py) — placeholder so imports never fail.
    __version__ = "0.0.0.dev0"
