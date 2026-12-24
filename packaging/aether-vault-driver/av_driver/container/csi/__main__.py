"""`python -m av_driver.container.csi --endpoint unix:///csi/csi.sock (--node-id NAME | --controller)`."""
from __future__ import annotations

import argparse
import os
import signal
import sys
import threading
from collections.abc import Sequence
from pathlib import Path

from av_driver.container.csi.driver import build
from av_driver.container.csi.node import Node
from av_driver.core import config, metrics
from av_driver.peer import cluster
from av_sdk import storage


def main(argv: Sequence[str] | None = None, stop: threading.Event | None = None) -> int:
    parser = argparse.ArgumentParser(prog="av-csi")
    parser.add_argument("--endpoint", default=os.environ.get("CSI_ENDPOINT", "unix:///csi/csi.sock"))
    parser.add_argument("--node-id", default=os.environ.get("AV_CSI_NODE_ID", ""))
    parser.add_argument("--controller", action="store_true")
    parser.add_argument("--state", default="/var/lib/av-csi")
    parser.add_argument("--metrics", metavar="HOST:PORT", help="answer GET /metrics here; needs AV_CSI_METRICS_TOKEN")
    parser.add_argument("--cache-gb", help="how much this node keeps; a `complete` volume has to fit")
    parser.add_argument("--allow-insecure", action="append", default=[], metavar="URL",
                        help="a registry that may get credentials over plain HTTP, such as one inside the cluster")
    parser.add_argument("--peers", metavar="SERVICE", help="a headless Service naming the other node plugins: ask them first")
    parser.add_argument("--peer-port", default=str(cluster.DEFAULT_PORT))
    parser.add_argument("--peer-ca", metavar="FOLDER", help="the authority's tls.crt and tls.key")
    parser.add_argument("--peer-registry", metavar="URL", help="the registry that says what a neighbour's workload may read")
    args = parser.parse_args(argv)
    if args.peers and not (args.peer_ca and args.peer_registry):
        parser.error("--peers needs --peer-ca and --peer-registry")
    if not args.controller and not args.node_id:
        parser.error("give --node-id (node plugin) or --controller")
    for url in args.allow_insecure:  # the controller resolves refs with a credential too
        storage.allow_insecure(url)
    node = None
    if not args.controller:
        if args.cache_gb:
            config.configure(sets={"disk_cache_gb": args.cache_gb})
        node = Node(Path(args.state), insecure=tuple(args.allow_insecure))
        node.recover()
    neighbours = None
    if args.peers and node is not None:
        # inherited by the mount processes, which ask the neighbours
        os.environ.update({cluster.SERVICE: args.peers, cluster.PORT: args.peer_port, cluster.AUTHORITY: args.peer_ca})
        neighbours = cluster.serve(args.peer_registry)
    exporter = None
    if args.metrics and node is not None:
        token = os.environ.get("AV_CSI_METRICS_TOKEN")
        exporter = metrics.serve(args.metrics, metrics.token_hash(token) if token else None, node.totals)
    if args.endpoint.startswith("unix://"):
        Path(args.endpoint[len("unix://"):]).unlink(missing_ok=True)  # left over from the last start
    server = build(args.endpoint, node=node, node_id=args.node_id, controller=args.controller)
    server.start()
    stop = stop or threading.Event()
    if threading.current_thread() is threading.main_thread():
        for name in ("SIGTERM", "SIGINT"):
            signal.signal(getattr(signal, name), lambda *_: stop.set())
    stop.wait()
    server.stop(10).wait()
    if neighbours is not None:
        neighbours.stop()
    if exporter is not None:
        exporter.shutdown()
        exporter.server_close()
    if node is not None:
        node.close()
    return 0


if __name__ == "__main__":  # pragma: no cover - the entry point; `main` is tested directly
    sys.exit(main())
