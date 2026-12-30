"""The listening side inside the runtime: only while something is shared or a pairing code is open."""
from __future__ import annotations

import ipaddress
import platform
import subprocess
import sys
import threading
import time

from av_driver.core import safemode, state
from av_driver.errors import DriverError
from av_driver.peer import client, server, store
from av_driver.rules import pairing

NETWORK_CHECK_SECONDS = 60.0
_network: tuple[float, bool] = (0.0, False)


def public_network() -> bool:
    """True on a Windows network marked "public": neighbours are not answered there. Asking Windows takes about a second,
    far longer than a neighbour waits, so only the first question is answered in line; later ones refresh in the background."""
    global _network
    if sys.platform != "win32":
        return False
    checked, public = _network
    if not checked:
        _ask_windows()
    elif time.monotonic() - checked >= NETWORK_CHECK_SECONDS:
        _network = (time.monotonic(), public)  # one refresh at a time
        threading.Thread(target=_ask_windows, daemon=True).start()
    return _network[1]


def _ask_windows() -> None:
    global _network
    try:
        answer = subprocess.run(["powershell", "-NoProfile", "-Command", "(Get-NetConnectionProfile).NetworkCategory"],
                                capture_output=True, text=True, timeout=10, creationflags=0x08000000).stdout
        _network = (time.monotonic(), "Public" in answer)
    except (OSError, subprocess.SubprocessError):  # no PowerShell: assume the cautious case
        _network = (time.monotonic(), True)


def paused_for(address: str) -> bool:
    """Whether the public-network pause applies: never to loopback, which no other computer can reach."""
    host = client.split_address(address)[0]
    return not ipaddress.ip_address(host).is_loopback and public_network()


def wanted() -> str | None:
    """The address to listen on, or None when nothing needs a listener."""
    current = state.load()
    if "peer" not in current["modules"] or not state.may_start(current) or not safemode.allows("peer"):
        return None
    data = store.load()
    open_code = any(pairing.usable(int(time.time()), c["expires"], False) for c in data["codes"])
    return data["listen"] if data["listen"] and (data["shares"] or open_code) else None


class Host:
    def __init__(self) -> None:
        self.server: server.PeerServer | None = None
        self.address = ""
        self.problem = ""

    def tick(self) -> bool:
        """Starts or stops the listener to match the settings; True while it is needed."""
        address = wanted()
        renewed = self.server is not None and self.server.identity.fingerprint != client.my_identity().fingerprint
        if address != self.address or renewed:
            self.stop()
            self.address = address or ""
            if address:
                try:
                    host, port = client.split_address(address)
                    identity = client.my_identity()
                    self.server = server.PeerServer(identity, server.Paired(identity, platform.node() or "peer"), host, port,
                                                    paused=lambda: paused_for(address))
                    self.server.start()
                    self.problem = ""
                except DriverError as error:
                    self.problem = str(error)
                    print(f"peer: {error}", file=sys.stderr)
        return self.server is not None

    def stop(self) -> None:
        if self.server is not None:
            self.server.stop()
            self.server = None
        self.address = ""
