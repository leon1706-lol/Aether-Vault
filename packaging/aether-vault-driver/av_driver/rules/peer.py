"""What a neighbour may get (Lean model: `DriverPeer`), and where a peer server may listen."""
from __future__ import annotations


def may_answer(paired: bool, revoked: bool, shared: bool, in_project: bool) -> bool:
    """Only a paired, unrevoked peer, only for a shared project, only objects a commit of that project holds."""
    return paired and not revoked and shared and in_project


def may_listen(private: bool, loopback: bool, unspecified: bool) -> bool:
    """A private or loopback address that was named; never a public one and never "every interface"."""
    return (private or loopback) and not unspecified
