"""Sharing the cache with other computers: paired peers and the fabric."""
import os
import sys

import click

from av_cli import driver_frame as host
from av_cli.core import current_output_mode

from .group import driver


@driver.group("peer")
def driver_peer() -> None:
    """Share verified pieces with your own computers. Off until you enable the peer module."""


PAUSED_NOTE = ("Paused: Windows marks this network as public, so nobody is answered. If this is your own network, set it to "
               "private in Windows settings.")


def _listen_note(address: str) -> str:
    note = f"This computer answers paired computers on {address}."
    if sys.platform == "win32":
        note += " Windows may ask about the firewall: allow private networks only. No rule is changed for you."
    return note


@driver_peer.command("pair")
@click.argument("code", required=False)
@click.option("--listen", metavar="ADDRESS:PORT", help="Where this computer can be reached: a private address.")
@click.option("--at", metavar="ADDRESS:PORT", help="Reach the other computer here instead, through a forwarded port.")
@click.option("--yes", is_flag=True, help="Pair without asking.")
def driver_peer_pair(code: str | None, listen: str | None, at: str | None, yes: bool) -> None:
    """Without CODE: print a one-time code. With the other computer's CODE: pair with it."""
    api = host.require_driver()
    if listen:
        host.guard(lambda: api.peer_listen(listen))
    if not code:
        data = host.guard(api.peer_code)
        host.show(data, "driver peer pair", [PAUSED_NOTE if data["paused"] else _listen_note(data["address"]), "On the other computer, within ten minutes:",
                                         f"  av driver peer pair {data['code']}", f"This computer: {data['fingerprint'][:16]}"])
        return
    offer = host.guard(lambda: api.peer_offer(code))
    question = f"Pair with the computer at {at or offer['address']} (certificate {offer['fingerprint'][:16]})?"
    if not yes and current_output_mode() != "json" and not click.confirm(question, default=False):
        raise click.Abort()
    data = host.guard(lambda: api.peer_pair(code, at or ""))
    host.show(data, "driver peer pair", [f"Paired with {data['name']} at {data['address']}. Nothing is shared until you say so: av driver peer share ."])


@driver_peer.command("list")
def driver_peer_list() -> None:
    """Paired computers and what you share."""
    data = host.guard(lambda: host.require_driver().peer_list())
    lines = [f"Listening on {data['listen']}" if data["listen"] else "Not listening"]
    lines += [PAUSED_NOTE] if data["paused"] else []
    lines += [f"{p['name']}  {p['address'] or 'asks only'}  {p['fingerprint'][:16]}{'  REVOKED' if p['revoked'] else ''}" for p in data["peers"]]
    lines += [f"shared: {project} ({root})" for project, root in data["shares"].items()] or ["Nothing is shared."]
    host.show(data, "driver peer list", lines)


@driver_peer.command("share")
@click.argument("repository", type=click.Path(exists=True, file_okay=False, path_type=str))
def driver_peer_share(repository: str) -> None:
    """Let paired computers ask for objects of this repository's commits."""
    data = host.guard(lambda: host.require_driver().peer_share(os.path.abspath(repository)))
    host.show(data, "driver peer share", [f"Paired computers may now ask for objects of {data['root']}."])


@driver_peer.command("unshare")
@click.argument("project")
def driver_peer_unshare(project: str) -> None:
    """Stop sharing a project (its id or its folder)."""
    data = host.guard(lambda: host.require_driver().peer_unshare(project))
    host.show(data, "driver peer unshare", [f"No longer sharing {data['project_id']}."])


@driver_peer.command("revoke")
@click.argument("name")
def driver_peer_revoke(name: str) -> None:
    """End a computer's access at once."""
    data = host.guard(lambda: host.require_driver().peer_revoke(name))
    host.show(data, "driver peer revoke", [f"{data['name']} can no longer ask for anything."])


@driver.group("fabric")
def driver_fabric() -> None:
    """One cache across a group of computers. Off until you enable the fabric module."""


def _fabric_lines(data: dict) -> list[str]:
    if not data["joined"]:
        return ["This computer is in no group."]
    lines = [f"{data['name']} ({data['role']}) on {data['listen']}, {data['copies']} copies of each object"]
    lines += [PAUSED_NOTE] if data["paused"] else []
    return lines + [f"  {m['name']}  {m['address']}  {m['state']}" for m in data["members"]]


@driver_fabric.command("create")
@click.option("--listen", required=True, metavar="ADDRESS:PORT", help="Where the other nodes reach this computer.")
@click.option("--name", default="", help="This node's name. Default: the computer's name.")
@click.option("--copies", default=2, show_default=True, type=click.IntRange(1, 3), help="Homes of each object.")
def driver_fabric_create(listen: str, name: str, copies: int) -> None:
    """Start a group with this computer as its authority. It serves the projects you share (av driver peer share)."""
    data = host.guard(lambda: host.require_driver().fabric_create(listen, name, copies))
    host.show(data, "driver fabric create", _fabric_lines(data) + ["Add a computer with: av driver fabric token"])


@driver_fabric.command("token")
def driver_fabric_token() -> None:
    """A one-time token with which another computer joins, valid for ten minutes."""
    data = host.guard(lambda: host.require_driver().fabric_token())
    host.show(data, "driver fabric token", ["On the other computer:", f"  av driver fabric join {data['token']} --listen ADDRESS:PORT"])


@driver_fabric.command("join")
@click.argument("token", required=False, default="")
@click.option("--listen", required=True, metavar="ADDRESS:PORT", help="Where the other nodes reach this computer.")
@click.option("--registry", default="", metavar="URL", help="Join the group a registry keeps (AV Main), as an admin.")
@click.option("--name", default="", help="This node's name. Default: the computer's name.")
def driver_fabric_join(token: str, listen: str, registry: str, name: str) -> None:
    """Join a group with its TOKEN, or the registry's group with --registry."""
    data = host.guard(lambda: host.require_driver().fabric_join(listen, token, registry, name))
    host.show(data, "driver fabric join", _fabric_lines(data))


@driver_fabric.command("status")
def driver_fabric_status() -> None:
    """This computer's place in the group and the health of the others."""
    data = host.guard(lambda: host.require_driver().fabric_status())
    host.show(data, "driver fabric status", _fabric_lines(data))


@driver_fabric.command("revoke")
@click.argument("name")
def driver_fabric_revoke(name: str) -> None:
    """Put a node out of the group at once."""
    data = host.guard(lambda: host.require_driver().fabric_revoke(name))
    host.show(data, "driver fabric revoke", [f"{data['name']} is out of the group."])


@driver_fabric.command("leave")
def driver_fabric_leave() -> None:
    """Leave the group and drop its certificate. When the owner leaves, the group has no authority any more."""
    data = host.guard(lambda: host.require_driver().fabric_leave())
    host.show(data, "driver fabric leave", ["Left the group."])
