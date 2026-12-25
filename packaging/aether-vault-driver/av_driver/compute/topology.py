"""Processors, the groups that share a large cache, NUMA nodes and container limits. Anything that cannot be read is simply
unknown: an empty group list means "treat all processors alike"."""
from __future__ import annotations

import ctypes
import os
import struct
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

RELATION_CORE, RELATION_NUMA, RELATION_CACHE = 0, 1, 2


@dataclass(frozen=True)
class Topology:
    allowed: tuple[int, ...]
    quota: int = 0  # processors a container limit allows; 0 = none
    groups: tuple[tuple[int, ...], ...] = ()  # processors sharing one level-3 cache
    cache_mb: tuple[int, ...] = ()  # that cache's size, per group
    nodes: tuple[tuple[int, ...], ...] = field(default=())
    efficiency: tuple[int, ...] = ()  # processors of the slower, thriftier kind (Intel E cores, Arm little cores)

    @property
    def big(self) -> int:
        """The group with the larger cache (AMD's 3D cache), or -1 when they are all the same."""
        if len(set(self.cache_mb)) < 2:
            return -1
        return self.cache_mb.index(max(self.cache_mb))

    def to_dict(self) -> dict[str, Any]:
        return {**asdict(self), "big": self.big}


def parse_cpu_list(text: str) -> tuple[int, ...]:
    """Linux's `0-7,16-23`."""
    out: list[int] = []
    for part in text.strip().split(","):
        low, _, high = part.partition("-")
        if low.strip().isdigit() and (not high or high.strip().isdigit()):
            out.extend(range(int(low), int(high or low) + 1))
    return tuple(out)


def parse_windows_caches(data: bytes) -> list[tuple[tuple[int, ...], int]]:
    """(processors, bytes) of every level-3 cache in `GetLogicalProcessorInformationEx(RelationCache)`'s answer."""
    found, at = [], 0
    while at + 48 <= len(data):
        relation, size = struct.unpack_from("<II", data, at)
        if size <= 0:
            break
        level, cache = data[at + 8], struct.unpack_from("<I", data, at + 12)[0]
        if relation == RELATION_CACHE and level == 3:
            mask, group = struct.unpack_from("<QH", data, at + 40)
            found.append((tuple(group * 64 + bit for bit in range(64) if mask >> bit & 1), cache))
        at += size
    return found


def parse_windows_nodes(data: bytes) -> tuple[tuple[int, ...], ...]:
    """The processors of every NUMA node in `GetLogicalProcessorInformationEx(RelationNumaNode)`'s answer, in node order."""
    found: dict[int, list[int]] = {}
    at = 0
    while at + 48 <= len(data):
        relation, size = struct.unpack_from("<II", data, at)
        if size <= 0:
            break
        if relation == RELATION_NUMA:
            node = struct.unpack_from("<I", data, at + 8)[0]
            mask, group = struct.unpack_from("<QH", data, at + 32)
            found.setdefault(node, []).extend(group * 64 + bit for bit in range(64) if mask >> bit & 1)
        at += size
    return tuple(tuple(found[node]) for node in sorted(found))


def parse_windows_efficiency(data: bytes) -> tuple[int, ...]:
    """The processors below the highest efficiency class in `GetLogicalProcessorInformationEx(RelationProcessorCore)`'s answer."""
    cores, at = [], 0
    while at + 48 <= len(data):
        relation, size = struct.unpack_from("<II", data, at)
        if size <= 0:
            break
        if relation == RELATION_CORE:
            mask, group = struct.unpack_from("<QH", data, at + 32)
            cores.append((data[at + 9], tuple(group * 64 + bit for bit in range(64) if mask >> bit & 1)))
        at += size
    best = max((kind for kind, _ in cores), default=0)
    return tuple(sorted(cpu for kind, cpus in cores if kind < best for cpu in cpus))


def _linux_efficiency(root: Path) -> tuple[int, ...]:
    """Intel says which cores are the small ones; Arm gives every core a capacity."""
    try:
        return parse_cpu_list((root.parent / "cpu_atom" / "cpus").read_text())
    except OSError:
        pass
    capacity = {}
    for path in root.glob("cpu/cpu[0-9]*/cpu_capacity"):
        try:
            capacity[int(path.parent.name[3:])] = int(path.read_text())
        except (OSError, ValueError):
            continue
    best = max(capacity.values(), default=0)
    return tuple(sorted(cpu for cpu, value in capacity.items() if value < best))


def _windows_relation(kind: int) -> bytes:  # pragma: no cover - the Windows call; its parsers are tested everywhere
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    needed = ctypes.c_uint32(0)
    kernel.GetLogicalProcessorInformationEx(kind, None, ctypes.byref(needed))
    buffer = ctypes.create_string_buffer(needed.value)
    if not kernel.GetLogicalProcessorInformationEx(kind, buffer, ctypes.byref(needed)):
        return b""
    return buffer.raw[:needed.value]


def _windows_caches() -> list[tuple[tuple[int, ...], int]]:  # pragma: no cover - the Windows call; its parser is tested everywhere
    return parse_windows_caches(_windows_relation(RELATION_CACHE))


def _linux_caches(root: Path) -> list[tuple[tuple[int, ...], int]]:
    found: dict[tuple[int, ...], int] = {}
    for index in sorted(root.glob("cpu/cpu[0-9]*/cache/index3")):
        try:
            cpus = parse_cpu_list((index / "shared_cpu_list").read_text())
            text = (index / "size").read_text().strip()
            found[cpus] = int(text[:-1]) * {"K": 1024, "M": 1 << 20}[text[-1]]
        except (OSError, ValueError, KeyError, IndexError):
            continue
    return sorted(found.items())


def _linux_nodes(root: Path) -> tuple[tuple[int, ...], ...]:
    nodes = []
    for node in sorted(root.glob("node/node[0-9]*/cpulist")):
        try:
            nodes.append(parse_cpu_list(node.read_text()))
        except OSError:
            continue
    return tuple(nodes)


def quota_of(text: str) -> int:
    """A cgroup `cpu.max` ("max 100000" or "200000 100000") as whole processors, 0 = no limit."""
    parts = text.split()
    if len(parts) != 2 or not parts[0].isdigit() or not parts[1].isdigit() or int(parts[1]) == 0:
        return 0
    return max(1, -(-int(parts[0]) // int(parts[1])))


def allowed_cpus() -> tuple[int, ...]:
    affinity = getattr(os, "sched_getaffinity", None)
    if affinity is not None:
        return tuple(sorted(affinity(0)))
    if sys.platform == "win32":  # pragma: no cover - the Windows call
        process, system = ctypes.c_size_t(0), ctypes.c_size_t(0)
        kernel = ctypes.WinDLL("kernel32")
        kernel.GetCurrentProcess.restype = ctypes.c_void_p
        kernel.GetProcessAffinityMask.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_size_t), ctypes.POINTER(ctypes.c_size_t)]
        if kernel.GetProcessAffinityMask(kernel.GetCurrentProcess(), ctypes.byref(process), ctypes.byref(system)) and process.value:
            return tuple(bit for bit in range(64) if process.value >> bit & 1)
    return tuple(range(os.cpu_count() or 1))


def detect(sys_root: Path = Path("/sys/devices/system"), cgroup: Path = Path("/sys/fs/cgroup/cpu.max")) -> Topology:
    try:
        quota = quota_of(cgroup.read_text())
    except OSError:
        quota = 0
    try:
        caches = _windows_caches() if sys.platform == "win32" else _linux_caches(sys_root)
    except (OSError, AttributeError, struct.error):
        caches = []
    try:
        nodes = parse_windows_nodes(_windows_relation(RELATION_NUMA)) if sys.platform == "win32" else _linux_nodes(sys_root)
    except (OSError, AttributeError, struct.error):
        nodes = ()
    try:
        small = parse_windows_efficiency(_windows_relation(RELATION_CORE)) if sys.platform == "win32" else _linux_efficiency(sys_root)
    except (OSError, AttributeError, struct.error):
        small = ()
    return Topology(allowed_cpus(), quota, tuple(cpus for cpus, _ in caches), tuple(size >> 20 for _, size in caches),
                    nodes, small)
