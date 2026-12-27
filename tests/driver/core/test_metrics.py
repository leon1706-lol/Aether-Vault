"""Metrics: off by default, local unless a token protects them, a fixed set of series, and totals that never go down."""
from __future__ import annotations

import json
import socket
import threading
import time
import urllib.error
import urllib.request

import pytest
from click.testing import CliRunner

from av_cli import main
from av_driver import api
from av_driver.core import metrics, runtime
from av_driver.errors import DriverError
from av_driver.fs.manager import MountManager
from tests.driver.filesystem.test_manager import FakeAdapter, big, home, read_file, repo, spec  # noqa: F401


def fetch(address, path="/metrics", token=None):
    request = urllib.request.Request(f"http://{address}{path}", headers={"Authorization": f"Bearer {token}"} if token else {})
    with urllib.request.urlopen(request, timeout=5) as answer:  # noqa: S310 - a local test server
        return answer.read().decode()


def test_rendering_addresses_and_settings(home):  # noqa: F811
    text = metrics.render({"mounts": 2, "transfer_seconds_total": 1.25})
    assert "av_driver_mounts 2\n" in text and "av_driver_transfer_seconds_total 1.250\n" in text
    assert text.count("# TYPE") == len(metrics.SERIES) <= 60 and "{" not in text
    assert metrics.split_address("[::1]:9") == ("::1", 9) and metrics.split_address(":9") == ("127.0.0.1", 9)
    assert metrics.is_local("localhost") and metrics.is_local("::1") and not metrics.is_local("10.0.0.1")
    assert not metrics.is_local("example.org")
    for bad in ("here", "h:x", "h:70000"):
        with pytest.raises(DriverError):
            metrics.split_address(bad)
    assert metrics.settings() is None
    assert metrics.switch_on()["token"] is None
    made = metrics.switch_on("0.0.0.0:9")
    assert made["token"] and made["token"] not in metrics.path().read_text() and metrics.settings()["token_hash"]
    metrics.switch_off()
    assert metrics.settings() is None
    with pytest.raises(DriverError, match="need a token"):
        metrics.serve("0.0.0.0:0", None, dict)
    metrics.record_gpu(10, 0.5)
    metrics.record_gpu(5, 0.5)
    assert metrics.gpu_totals() == {"bytes": 15.0, "seconds": 1.0}


def test_the_endpoint_asks_for_the_token_and_serves_one_path(home):  # noqa: F811
    server = metrics.serve("127.0.0.1:0", metrics._digest("secret"), lambda: {"mounts": 1})
    address = f"127.0.0.1:{server.server_address[1]}"
    try:
        assert "av_driver_mounts 1" in fetch(address, token="secret")
        for wrong in (None, "guess"):
            with pytest.raises(urllib.error.HTTPError) as refused:
                fetch(address, token=wrong)
            assert refused.value.code == 401
        with pytest.raises(urllib.error.HTTPError) as other:
            fetch(address, "/", token="secret")
        assert other.value.code == 404
        with pytest.raises(DriverError, match="cannot listen"):
            metrics.serve(address.replace("127.0.0.1", "256.0.0.1"), "x", dict)
    finally:
        server.shutdown()
        server.server_close()


def test_the_runtime_counts_mounts_also_after_they_ended(home, repo):  # noqa: F811
    big(repo)
    served = runtime.Runtime()
    served.manager = MountManager(FakeAdapter(), wait=5)
    record = served.manager.mount(spec(home, repo))
    host = served.manager._mounted[record["id"]].host
    content = read_file(host, "w.bin")
    read_file(host, "w.bin")
    running = served.measured()
    assert running["mounts"] == 1 and running["served_bytes_total"] == 2 * len(content) and running["fetched_bytes_total"] >= len(content)
    assert running["cache_misses_total"] >= 1 and running["cache_bytes"] >= 0
    served.manager.unmount("m")
    after = served.measured()
    assert after["mounts"] == 0 and after["served_bytes_total"] == running["served_bytes_total"]
    assert served.apply_metrics() is None
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    metrics.switch_on(f"127.0.0.1:{port}")
    assert served.apply_metrics() == f"127.0.0.1:{port}" and "av_driver_served_bytes_total" in fetch(f"127.0.0.1:{port}")
    assert served.methods()["metrics"].handler({"apply": True})["listening"] == f"127.0.0.1:{port}"
    metrics.switch_off()
    assert served.apply_metrics() is None
    served.shutdown()


def test_the_command_and_a_real_runtime(home):  # noqa: F811
    def av(*args, code=0):
        result = CliRunner().invoke(main.cli, ["--output", "json", "driver", "metrics", *args])
        assert result.exit_code == code, (result.output, result.exception)
        return json.loads(result.output)

    assert av()["data"]["enabled"] is False
    assert av("--listen", "127.0.0.1:0", code=28)["ok"] is False
    api.enable(None)
    av("--listen", "127.0.0.1:0", "--off", code=15)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    try:
        data = av("--listen", f"127.0.0.1:{port}")["data"]
        assert data["enabled"] and data["listening"] == f"127.0.0.1:{port}" and "av_driver_mounts 0" in data["text"]
        assert "av_driver_mounts 0" in fetch(f"127.0.0.1:{port}")
        assert "served on" in CliRunner().invoke(main.cli, ["driver", "metrics"]).output
        assert av("--off")["data"]["enabled"] is False
        with pytest.raises((urllib.error.URLError, OSError)):
            fetch(f"127.0.0.1:{port}")
        assert "are off" in CliRunner().invoke(main.cli, ["driver", "metrics"]).output
    finally:
        runtime.stop_runtime()


def test_settings_applied_from_two_threads_leave_one_server(driver_home, monkeypatch):
    """The startup thread and a client's request can apply the settings at the same moment."""
    made, real = [], metrics.serve

    def slow(*args):
        time.sleep(0.05)
        made.append(real(*args))
        return made[-1]

    monkeypatch.setattr(metrics, "serve", slow)
    metrics.switch_on("127.0.0.1:0")
    host = runtime.Runtime()
    threads = [threading.Thread(target=host.apply_metrics) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    metrics.switch_off()
    host.apply_metrics()
    assert len(made) == 4 and host.exporter is None and all(server.socket.fileno() == -1 for server in made)


def test_a_port_in_use_is_refused(driver_home):
    first = metrics.serve("127.0.0.1:0", None, dict)
    try:
        with pytest.raises(DriverError, match="cannot listen"):
            metrics.serve(f"127.0.0.1:{first.server_address[1]}", None, dict)
    finally:
        first.shutdown()
        first.server_close()
