import contextlib
import json
import threading
import sys
import importlib
import os
import shutil
import socket
import tempfile
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

# Must run before ANY test module is imported: server.py builds CASStorage(DATA_DIR) at
# import time, defaulting to '/data' when AV_DATA_DIR is unset, which dies at collection
# with PermissionError on jobs (e.g. nightly.yml) that don't export it themselves.
os.environ.setdefault("AV_DATA_DIR", tempfile.mkdtemp(prefix="av-test-data-"))

# database.py/redis_cache.py read these at import. Any earlier test module that imports the server
# would otherwise freeze the compose-internal `db`/`redis` hosts before test_server.py sets the
# real test URLs, which only bites when a live stack is up. Same values test_server.py assigns.
os.environ["DATABASE_URL"] = os.environ.get(
    "AV_TEST_DATABASE_URL", "postgresql+asyncpg://av_user:av_password@localhost:5432/aether_vault_test")
os.environ["REDIS_URL"] = os.environ.get("AV_TEST_REDIS_URL", "redis://localhost:6379/1")
os.environ.setdefault("AV_DB_POOL_SIZE", "2")  # small on purpose: many servers share one test Postgres
os.environ.setdefault("AV_DB_MAX_OVERFLOW", "3")
# The app role too: a module that imports the server before test_server.py would otherwise leave
# row-level security switched off for the whole run.
_db = urlsplit(os.environ["DATABASE_URL"])
os.environ["AV_APP_DATABASE_URL"] = os.environ.get("AV_TEST_APP_DATABASE_URL", urlunsplit(
    _db._replace(netloc="av_app:av_app_password@" + _db.netloc.rsplit("@", 1)[-1])))

# V1.5.0: the test suite drives commands via CliRunner().invoke(cli, ...) directly, which
# never goes through av_cli.launcher's daemon-or-fallback decision -- so this isn't strictly
# load-bearing today, but it's a cheap, explicit guarantee that a real `av daemon` a
# developer happens to have running for some OTHER repo can never be reached from a test
# (endpoint_key is repo-path-scoped, so it structurally couldn't be anyway -- belt and
# braces). tests/test_daemon.py drives daemon_client/daemon.py directly and needs the real
# path enabled for that, so it clears this per-test via its own autouse fixture.
os.environ.setdefault("AV_NO_DAEMON", "1")
# Quiet mode looks at the real machine (a game, the battery); tests decide for themselves.
os.environ.setdefault("AV_QUIET", "off")

# No background job loop in tests: they call the jobs themselves with a fixed clock.
os.environ.setdefault("AV_JOBS", "0")

# One fake user profile for the whole run, from here on: collection and module- or session-wide fixtures run before any
# per-test fixture and would otherwise read and write the owner's real ~/.aether-vault, their sign-in included.
os.environ.setdefault("AV_TEST_REAL_HOME", str(Path.home()))  # xdist workers inherit the fake profile, not this
SESSION_HOME = Path(tempfile.mkdtemp(prefix="avh-", dir="/tmp" if os.name != "nt" and os.path.isdir("/tmp") else None))
for _name in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME"):
    os.environ[_name] = str(SESSION_HOME)

# A developer's own registry: `av init` names localhost:8000, so without this a test's commit is pushed to it. CI starts
# its own throwaway registry there, and AV_TEST_LIVE_REGISTRY=1 asks for the live tests on purpose.
LIVE_REGISTRY_ALLOWED = bool(os.environ.get("CI") or os.environ.get("AV_TEST_LIVE_REGISTRY"))
if not LIVE_REGISTRY_ALLOWED:
    _connect = socket.socket.connect

    def _connect_elsewhere(self, address):
        if isinstance(address, tuple) and address[1] == 8000 and address[0] in ("127.0.0.1", "::1"):
            raise ConnectionRefusedError("tests do not reach a developer's registry (AV_TEST_LIVE_REGISTRY=1 allows it)")
        return _connect(self, address)

    socket.socket.connect = _connect_elsewhere

import importlib.abc
import importlib.util

import pytest
from click.testing import CliRunner


class _OneModuleEach(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    """Tests name the code `python.av_cli...`, the packages name each other `av_cli...`: both must be the same module
    object, as in an installed `av`, or a patch reaches only one of two copies."""

    def find_spec(self, name, path=None, target=None):
        return importlib.util.spec_from_loader(name, self) if name.startswith("python.av_") else None

    def create_module(self, spec):
        module = importlib.import_module(spec.name.removeprefix("python."))
        spec.loader_state = module.__spec__  # the import system overwrites it next
        return module

    def exec_module(self, module):
        module.__spec__ = module.__spec__.loader_state


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
sys.meta_path.insert(0, _OneModuleEach())

from python.av_cli.main import cli

# A feature's module is loaded on its first use. One first used while a test had a name replaced would keep the fake for
# the rest of the worker (`from x import name`), so all of them are loaded before any test runs.
_PACKAGES = Path(__file__).resolve().parents[1] / "python"
for _file in sorted((_PACKAGES / "av_areas").rglob("*.py")):
    _parts = _file.relative_to(_PACKAGES).with_suffix("").parts
    if "server" not in _parts and _parts[-1] != "__init__":
        with contextlib.suppress(ImportError):  # a part that needs an extra this environment does not have
            importlib.import_module(".".join(_parts))

try:
    from hypothesis import HealthCheck, settings

    settings.register_profile("ci", max_examples=200, derandomize=True, deadline=None,
                              suppress_health_check=[HealthCheck.too_slow])
    settings.register_profile("dev", deadline=None)
    settings.register_profile("light", max_examples=25, deadline=None)
    settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "dev"))
except ImportError:  # the `dev` extra is optional for plain test runs
    pass

# Files whose tests cannot run beside others: a real daemon process, timing/memory gates, a
# live registry stack. `av test --workers N` runs `-m "not serial"` in parallel, then these alone.
_SERIAL_FILES = {
    "test_server_scim.py", "test_server_rsi_api.py", "test_server_saml.py", "test_server_oidc.py", "test_server_hardening.py", "test_server_gaps.py",
    "test_server_route_matrix.py", "test_daemon.py", "test_migrations_platform.py", "test_audit_deploy.py", "test_scim_live.py", "test_perf_gate.py", "test_memory_gate.py", "test_speedcheck.py", "test_server.py",
    "test_engine_healthcheck.py", "test_launcher_native.py", "test_benchmark_mapping.py",
    "test_server_auth_hardening.py", "test_entitlements.py",  # live database: rows and token caches would race
    "test_benchmark_lowmem.py", "test_lowmem_tests.py",
    "test_wheel_packaging.py",  # concurrent wheel builds fight over build/
    "test_writeback.py", "test_workload_tokens.py", "test_fabric_registry.py",  # the same live database
}


# Fixtures of the shared test database (the registry's test client, a real registry): their users never run beside each other,
# whatever file they are in.
_DATABASE_FIXTURES = {"client", "make_registry"}


def pytest_collection_modifyitems(items):
    for item in items:
        if os.path.basename(str(item.fspath)) in _SERIAL_FILES or _DATABASE_FIXTURES & set(getattr(item, "fixturenames", ())):
            item.add_marker(pytest.mark.serial)


# Env that changes CLI/perf behaviour; a developer's shell must not leak into a test.
_LEAKY_ENV = (
    "AV_PROFILE", "AV_THREADS", "AV_STAGE_BUFFER_MB", "AV_STAGE_FUSED", "AV_STAGE_WORKERS",
    "AV_NATIVE_THREADS", "AV_TEST_WORKERS", "AV_REMOTE_URL", "AV_SERVER_URL", "AV_TOKEN", "AV_RUN_ID",
)


@pytest.fixture(scope="session")
def isolated_home():
    """The fake home of this session, so tests never read the owner's real `~/.aether-vault`.
    Kept short: the daemon's unix socket lives under it and macOS caps socket paths at 104 bytes."""
    return SESSION_HOME


def pytest_unconfigure(config):
    shutil.rmtree(SESSION_HOME, ignore_errors=True)


@pytest.fixture(autouse=True)
def _isolate_user_config(isolated_home, monkeypatch):
    """Points every user-level path at `isolated_home` and clears env that would change
    behaviour. `fsutil.USER_CONFIG_DIR` is resolved at import, so the module attribute is
    patched too; a test's own monkeypatch still wins (it runs after this autouse fixture)."""
    for var in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME"):
        monkeypatch.setenv(var, str(isolated_home))
    for var in _LEAKY_ENV:
        monkeypatch.delenv(var, raising=False)
    from python.av_engine import fsutil
    from python.av_engine import perfprofile

    # `av_cli` and `python.av_cli` are separate module objects, each with its own copy of the path.
    for module in (fsutil, importlib.import_module("av_engine.fsutil")):
        monkeypatch.setattr(module, "USER_CONFIG_DIR", isolated_home / ".aether-vault")
    perfprofile.reset_cache()
    yield
    perfprofile.reset_cache()


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """An initialized .av repository in a temp directory, with cwd set to it."""
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(cli, ["init", "--mode", "local", "--yes", "--no-repl"])
    assert result.exit_code == 0, result.output
    return tmp_path


@pytest.fixture
def unreachable_client(monkeypatch):
    """Forces `VaultClient.server_available()` to return False regardless of what's
    actually reachable -- a real dev stack can genuinely be up on localhost:8000, in which
    case a test's "no server configured" assumption silently becomes false. Any test
    asserting `unreachable_queued`/13 behavior must request this fixture.

    Patches BOTH `python.av_engine.client` and the bare `av_engine.client` import: they resolve
    to the same file but are distinct module objects, and core.py/av_sdk each import via
    a different one -- patching only one leaves the SDK seam hitting the real server."""
    import python.av_engine.client as client_module

    class _UnreachableClient(client_module.VaultClient):
        def server_available(self) -> bool:
            return False

    monkeypatch.setattr(client_module, "VaultClient", _UnreachableClient)
    try:
        import av_engine.client as bare_client_module
    except ImportError:
        bare_client_module = None
    if bare_client_module is not None and bare_client_module is not client_module:
        monkeypatch.setattr(bare_client_module, "VaultClient", _UnreachableClient)


def pytest_terminal_summary(terminalreporter, exitstatus, config):
    """Explains skips-by-design at the end of the run, instead of a bare '36 skipped'
    that reads as a warning sign."""
    from skipsummary import classify_skip, extract_reason, format_skip_note

    skipped = terminalreporter.stats.get("skipped", [])
    buckets: dict[str, int] = {}
    for report in skipped:
        buckets[classify_skip(extract_reason(report))] = \
            buckets.get(classify_skip(extract_reason(report)), 0) + 1

    note = format_skip_note(buckets)
    if note:
        terminalreporter.write_line("\n" + note + "\n")


TEARDOWN_WATCHDOG_SECONDS = 120.0


def dump_exit_blockers(stream=None) -> list[str]:
    """Names of the live non-daemon threads (what keeps the interpreter from exiting), and every thread's stack, written to `stream`."""
    import traceback

    stream = stream or sys.stderr
    live = {t.ident: t for t in threading.enumerate()}
    blockers = [f"{t.name} ({type(t).__name__})" for t in live.values() if t is not threading.current_thread() and not t.daemon]
    print(f"teardown watchdog: non-daemon threads still alive: {blockers or 'none'}", file=stream, flush=True)
    for ident, frame in sys._current_frames().items():
        thread = live.get(ident)
        print(f"--- thread {thread.name if thread else ident} (daemon={thread.daemon if thread else '?'})", file=stream)
        print("".join(traceback.format_stack(frame)), file=stream, end="", flush=True)
    return blockers


def teardown_watchdog(tests_failed, *, seconds: float = TEARDOWN_WATCHDOG_SECONDS, exit_process=os._exit) -> threading.Timer:
    """After the last test: if the process hasn't gone in `seconds`, say so and leave with what the tests decided. On Windows CI a shutdown hang at pool close
    (Probleme.md #184, #214) outlives every passing test until the job's timeout, and reads as a cancelled run. `tests_failed` is read when it fires."""

    def leave() -> None:
        status = 1 if tests_failed() else 0
        print(f"\nteardown watchdog: still alive {seconds:.0f}s after the last test, a shutdown hang; leaving with status {status}", file=sys.stderr, flush=True)
        dump_exit_blockers()
        exit_process(status)

    timer = threading.Timer(seconds, leave)
    timer.daemon = True
    timer.start()
    return timer


def pytest_runtest_teardown(item, nextitem):
    # Session fixtures are torn down inside the last test's teardown, which is where it hangs, so `pytest_sessionfinish` would be too late.
    if nextitem is None and os.environ.get("CI") and sys.platform == "win32":
        teardown_watchdog(lambda: item.session.testsfailed > 0)



@pytest.fixture(autouse=True)
def _isolate_license_keys(tmp_path_factory, monkeypatch):
    """`av owner license-keygen` writes the public half into the package; a test must never reach the shipped file.
    A test's own patch still wins."""
    import av_core.license_check

    copy = tmp_path_factory.mktemp("license-keys") / "license_keys.json"
    copy.write_bytes(av_core.license_check.KEYS_PATH.read_bytes())
    for name in ("av_core.license_check", "python.av_core.license_check"):
        if name in sys.modules:
            monkeypatch.setattr(sys.modules[name], "KEYS_PATH", copy)
    yield


@pytest.fixture(autouse=True)
def _no_shared_registry_clients():
    """`client.shared_client` caches per process; tests patch VaultClient, so each starts and ends with an empty cache.
    `av_engine.client` and `python.av_engine.client` are distinct module objects with a cache each, so both are cleared."""
    def clear():
        for name in ("python.av_engine.client", "av_engine.client"):
            module = sys.modules.get(name)  # never import here: a test may have patched importlib.import_module
            if module is None:
                continue
            drop = getattr(module, "drop_shared_clients", None)  # a test may have swapped in a stub module
            if drop:
                drop()

    clear()
    yield
    clear()


@pytest.fixture
def export_signing_key(tmp_path_factory, monkeypatch):
    """An ed25519 key for `av registry export` / `av admin backup`, which sign their manifest when one is configured."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    path = tmp_path_factory.mktemp("exportkey") / "sign.pem"
    path.write_bytes(Ed25519PrivateKey.generate().private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    monkeypatch.setenv("AV_AUDIT_SIGNING_KEY_PATH", str(path))
    return path


@pytest.fixture(autouse=True)
def _legacy_tests_post_synthetic_commit_hashes(request, monkeypatch):
    """Most server tests post commits with made-up hashes. The registry's hash recomputation is switched off for them;
    a test that wants the real behaviour requests `strict_commit_hash`."""
    if "strict_commit_hash" in request.fixturenames:
        return
    monkeypatch.setenv("AV_VERIFY_COMMIT_HASH", "0")  # a server module imported or reloaded later reads this
    for name in ("python.av_server.server", "av_server.server"):
        module = sys.modules.get(name)
        if module is not None:
            monkeypatch.setattr(module, "VERIFY_COMMIT_HASH", False)


@pytest.fixture
def strict_commit_hash(monkeypatch):
    monkeypatch.setenv("AV_VERIFY_COMMIT_HASH", "1")
    for name in ("python.av_server.server", "av_server.server"):
        module = sys.modules.get(name)
        if module is not None:
            monkeypatch.setattr(module, "VERIFY_COMMIT_HASH", True)


# -- CI parts --------------------------------------------------------------------------------------------------
def pytest_addoption(parser):
    group = parser.getgroup("av")
    group.addoption("--av-part", help="run one part of the tests, as PART/PARTS (scripts/ci_split.py)")
    group.addoption("--av-split", choices=("file", "test"), default="file", help="keep files together, or divide single tests")
    group.addoption("--av-ids", help="write what was collected and what this part runs to this file")
    group.addoption("--av-group", default="tests", help="the name the parts of one run share")


@pytest.hookimpl(specname="pytest_collection_modifyitems", trylast=True)  # after `-m` has dropped what this run does not include
def pytest_run_one_part(config, items):
    wanted = config.getoption("--av-part")
    if not wanted:
        return
    from scripts import ci_split

    part, parts = (int(number) for number in wanted.split("/"))
    collected = [item.nodeid for item in items]
    mine = set(ci_split.select(collected, ci_split.read_durations(), part, parts, config.getoption("--av-split")))
    dropped = [item for item in items if item.nodeid not in mine]
    items[:] = [item for item in items if item.nodeid in mine]
    config.hook.pytest_deselected(items=dropped)
    target = config.getoption("--av-ids")
    if target and getattr(config, "workerinput", {}).get("workerid", "gw0") == "gw0":  # every worker collects the same
        record = {"group": config.getoption("--av-group"), "part": part, "parts": parts, "collected": collected,
                  "ran": [item.nodeid for item in items]}
        Path(target).write_text(json.dumps(record), encoding="utf-8")
