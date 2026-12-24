#!/usr/bin/env python3
"""The official `csi-sanity` suite against the CSI driver, with a scratch repository and a stand-in registry on this
machine. Linux with FUSE; needs the `csi-sanity` program on PATH or in $CSI_SANITY, and a source checkout.

    python scripts/csi_sanity.py [-- extra csi-sanity arguments]
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from http.server import BaseHTTPRequestHandler
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def registry(repo: Path):
    """The test suite's registry stand-in, plus the exchange of a pod token for a registry credential."""
    sys.path.insert(0, str(ROOT))
    from tests.driver.stubregistry import StubRegistry

    stub = StubRegistry(repo)
    handler: type[BaseHTTPRequestHandler] = stub.server.RequestHandlerClass

    def do_POST(self) -> None:  # noqa: N802 - the name http.server asks for
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self._json({"token": "sanity-credential", "project_id": stub.project_id, "limits": {}})

    handler.do_POST = do_POST
    return stub


def main(argv: list[str]) -> int:
    program = os.environ.get("CSI_SANITY") or shutil.which("csi-sanity")
    if not program:
        print("csi-sanity is not installed: see https://github.com/kubernetes-csi/csi-test", file=sys.stderr)
        return 2
    base = Path(tempfile.mkdtemp(prefix="av-sanity-"))
    repo = base / "repo"
    repo.mkdir()
    env = {**os.environ, "AV_DRIVER_HOME": str(base / "home" / "driver"), "AV_NO_DAEMON": "1"}
    av = [sys.executable, "-m", "av_cli.main"]
    for command in (["init"], ["add", "data.bin"], ["commit", "-m", "sanity", "--no-upload"]):
        (repo / "data.bin").write_bytes(b"sanity" * 1000)
        subprocess.run(av + command, cwd=repo, env=env, check=True, stdout=subprocess.DEVNULL)
    stub = registry(repo)
    commit = stub.branches["main"]
    (base / "parameters.yaml").write_text(json.dumps({"server": stub.url, "commit": commit, "guarantee": "on-demand"}))
    secret = {"token": "pod-token"}
    (base / "secrets.yaml").write_text(json.dumps({"CreateVolumeSecret": secret, "NodePublishVolumeSecret": secret,
                                                   "ControllerValidateVolumeCapabilitiesSecret": secret}))
    plugin = [sys.executable, "-m", "av_driver.container.csi", "--allow-insecure", stub.url]
    sockets = {name: f"unix://{base}/{name}.sock" for name in ("node", "controller")}
    servers = [subprocess.Popen(plugin + ["--endpoint", sockets["node"], "--node-id", "sanity", "--state", str(base / "state")], env=env),
               subprocess.Popen(plugin + ["--endpoint", sockets["controller"], "--controller"], env=env)]
    try:
        deadline = time.monotonic() + 30
        while not all(Path(s.removeprefix("unix://")).exists() for s in sockets.values()):
            if time.monotonic() > deadline or any(s.poll() is not None for s in servers):
                print("the CSI driver did not start", file=sys.stderr)
                return 1
            time.sleep(0.1)
        done = subprocess.run([program, f"--csi.endpoint={sockets['node']}", f"--csi.controllerendpoint={sockets['controller']}",
                               f"--csi.testvolumeparameters={base / 'parameters.yaml'}", f"--csi.secrets={base / 'secrets.yaml'}",
                               f"--csi.mountdir={base / 'mount'}", f"--csi.stagingdir={base / 'staging'}", "--ginkgo.no-color",
                               "--ginkgo.succinct", *argv], env=env, check=False, timeout=600)
        return done.returncode
    finally:
        for server in servers:
            server.terminate()
        for server in servers:
            server.wait(30)
        stub.stop()
        shutil.rmtree(base, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main([a for a in sys.argv[1:] if a != "--"]))
