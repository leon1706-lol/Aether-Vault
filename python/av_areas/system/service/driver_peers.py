"""Sharing the cache with other computers: paired peers and the fabric."""
from __future__ import annotations

import os

from .. import contracts
from .driver_common import api


def listen(request: contracts.PeerListen, context) -> dict:
    return api(context).peer_listen(request.address)


def pairing_code(request: contracts.Nothing, context) -> dict:
    return api(context).peer_code()


def offer(request: contracts.PeerCode, context) -> dict:
    return api(context).peer_offer(request.code)


def pair(request: contracts.PeerPair, context) -> dict:
    return api(context).peer_pair(request.code, request.at)


def peers(request: contracts.Nothing, context) -> dict:
    return api(context).peer_list()


def share(request: contracts.PeerRepository, context) -> dict:
    return api(context).peer_share(os.path.abspath(request.path))


def unshare(request: contracts.DriverNamed, context) -> dict:
    return api(context).peer_unshare(request.name)


def revoke(request: contracts.DriverNamed, context) -> dict:
    return api(context).peer_revoke(request.name)


def create_fabric(request: contracts.FabricCreate, context) -> dict:
    return api(context).fabric_create(request.listen, request.name, request.copies)


def fabric_token(request: contracts.Nothing, context) -> dict:
    return api(context).fabric_token()


def join_fabric(request: contracts.FabricJoin, context) -> dict:
    return api(context).fabric_join(request.listen, request.token, request.registry, request.name)


def fabric_status(request: contracts.Nothing, context) -> dict:
    return api(context).fabric_status()


def revoke_node(request: contracts.DriverNamed, context) -> dict:
    return api(context).fabric_revoke(request.name)


def leave_fabric(request: contracts.Nothing, context) -> dict:
    return api(context).fabric_leave()
