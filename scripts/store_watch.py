"""Runs a submitted plugin's tests and watches what the plugin itself does: which addresses it asks for, which files it
touches and whether it starts programs. Anything its manifest did not declare fails the check.

Used by `.github/workflows/store-submit.yml` inside a container without network. It sees what goes through Python; it
is a help for the maintainer who decides, not a sandbox."""
from __future__ import annotations

import argparse
import fnmatch
import json
import os
import sys
import tempfile
from pathlib import Path

LOCAL = ("localhost", "127.0.0.1", "::1", "0.0.0.0", "", None)
SYSTEM_FILES = ("/etc/localtime", "/etc/mime.types", "/etc/hosts", "/etc/resolv.conf", "/etc/ssl/*",
                "/usr/share/zoneinfo/*", "/proc/self/*", "/dev/urandom")
STARTS = ("subprocess.Popen", "os.system", "os.exec", "os.posix_spawn", "os.spawn", "os.fork", "os.startfile")
#: events that change what is on disk -> which arguments are paths
CHANGES = {"os.remove": (0,), "os.rmdir": (0,), "os.mkdir": (0,), "os.truncate": (0,), "os.chmod": (0,),
           "os.rename": (0, 1), "os.link": (1,), "os.symlink": (1,), "shutil.rmtree": (0,)}


def _norm(path: str | bytes | os.PathLike) -> str:
    return os.path.normcase(os.path.realpath(os.fsdecode(path)))


def _below(path: str, folders: tuple[str, ...]) -> bool:
    return any(path == folder or path.startswith(folder.rstrip(os.sep) + os.sep) for folder in folders)


class Watch:
    def __init__(self, watched: str, permissions: dict, tests: str, temporary: str | None = None):
        self.watched = _norm(watched)
        self.permissions = permissions
        self.temporary = (_norm(temporary or tempfile.gettempdir()),)
        self.readable = self.temporary + tuple(_norm(p) for p in (sys.prefix, sys.base_prefix, sys.exec_prefix, tests,
                                                                  watched))
        self.found: list[str] = []
        self._busy = False

    def _plugin_runs(self) -> bool:
        frame = sys._getframe(1)
        while frame is not None:
            name = frame.f_code.co_filename
            if not name.startswith("<") and _below(os.path.normcase(os.path.abspath(name)), (self.watched,)):
                return True
            frame = frame.f_back
        return False

    def _declared(self, key: str, value: str) -> bool:
        return any(fnmatch.fnmatch(value, pattern) or _below(value, (os.path.normcase(pattern),))
                   for pattern in self.permissions.get(key, ()))

    def _host(self, host: object) -> str | None:
        if isinstance(host, bytes):
            host = host.decode("utf-8", "replace")
        if host in LOCAL or self._declared("network", str(host)):
            return None
        return f"asks for the address {host}, which permissions.network does not name"

    def _file(self, path: object, writes: bool) -> str | None:
        if not isinstance(path, (str, bytes, os.PathLike)):
            return None  # a descriptor that is already open
        found = _norm(path)
        if "__pycache__" in found or found == _norm(os.devnull):
            return None
        if writes:
            if (_below(found, self.temporary) and not _below(found, (self.watched,))) or \
                    self._declared("write_paths", found):
                return None
            return f"writes {found}, which permissions.write_paths does not name"
        if _below(found, self.readable) or self._declared("read_paths", found) or \
                any(fnmatch.fnmatch(found, pattern) for pattern in SYSTEM_FILES):
            return None
        return f"reads {found}, which permissions.read_paths does not name"

    def judge(self, event: str, args: tuple) -> list[str]:
        """What is wrong with one audited action of the plugin; empty when it is allowed or says nothing."""
        if event == "open":
            path, mode, flags = args
            writes = any(c in mode for c in "wax+") if isinstance(mode, str) else \
                bool(flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC))
            return [w for w in [self._file(path, writes)] if w]
        if event in CHANGES:
            return [w for i in CHANGES[event] if (w := self._file(args[i], True))]
        if event in ("socket.getaddrinfo", "socket.gethostbyname"):
            return [w for w in [self._host(args[0])] if w]
        if event in ("socket.connect", "socket.sendto"):
            address = args[1]
            return [w for w in [self._host(address[0])] if w] if isinstance(address, tuple) else []
        if event in STARTS and not self.permissions.get("subprocess"):
            return [f"starts a program ({event}) without permissions.subprocess"]
        if event == "ctypes.dlopen":
            return [f"loads native code ({args[0]}), which this check cannot follow"]
        return []

    def hook(self, event: str, args: tuple) -> None:
        if self._busy or (event != "open" and event not in CHANGES and event not in STARTS
                          and not event.startswith(("socket.", "ctypes."))):
            return
        self._busy = True  # judging opens nothing, but resolving a path may audit again
        try:
            if self._plugin_runs():
                for wrong in self.judge(event, args):
                    if wrong not in self.found:
                        self.found.append(wrong)
        finally:
            self._busy = False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("--watch", required=True, help="the folder the plugin is installed in")
    parser.add_argument("--entry", required=True, type=Path, help="the store entry with the declared permissions")
    parser.add_argument("tests", help="the plugin's tests")
    parser.add_argument("options", nargs=argparse.REMAINDER, help="passed to pytest")
    args = parser.parse_args(argv)

    import pytest

    permissions = json.loads(args.entry.read_text(encoding="utf-8"))["versions"][-1]["permissions"]
    watch = Watch(args.watch, permissions, args.tests)
    sys.addaudithook(watch.hook)
    code = int(pytest.main([args.tests, *args.options]))
    if watch.found:
        for wrong in watch.found:  # here, not as it happens: pytest captures the output of a test
            print(f"behaviour: the plugin {wrong}")
        print(f"behaviour: {len(watch.found)} thing(s) the manifest does not declare")
        return code or 1
    print("behaviour: nothing outside what the manifest declares")
    return code


if __name__ == "__main__":
    sys.exit(main())
