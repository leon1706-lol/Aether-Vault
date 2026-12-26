"""The result as Markdown, and the check against this computer's budgets."""
from __future__ import annotations

from typing import Any

from av_driver.bench.run import WAYS, WORKLOADS

TITLES = {"local": "Plain local files", "sdk": "SDK", "download": "Full download, then read",
          "mount_cold": "Mount, empty cache", "mount_warm": "Mount, warm cache"}

USED = {"cpu_s_per_gb": "CPU seconds of the Driver per GB served, its starts included", "peak_memory_mb": "Peak memory of the Driver, MB",
        "cache_hit_rate": "Cache hit rate", "served_mb": "Served to programs, MB", "fetched_mb": "Fetched from the source, MB"}


def _cell(entry: dict[str, float] | None, unit: str = "") -> str:
    return "not measured" if not entry else f"{entry['median']:g}{unit} ± {entry['spread']:g}"


def markdown(result: dict[str, Any]) -> str:
    lines = ["## Five ways of reading", "",
             f"AV Driver {result['driver']}, {result['machine']['system']}, {result['runs']} runs, median ± median deviation, "
             f"mixed order{', quick data set' if result['quick'] else ''}. \"Empty cache\" means the Driver's own caches; the "
             "operating system may still hold the files. Bytes are verified when they arrive; cached bytes are checked again: "
             f"{result.get('cache_verify', 'not recorded')}.", "",
             "| Throughput, MB/s | " + " | ".join(WORKLOADS.values()) + " |", "|---|" + "---|" * len(WORKLOADS)]
    for way in WAYS:
        lines.append(f"| {TITLES[way]} | " + " | ".join(_cell(result["throughput_mb_s"][kind].get(way)) for kind in WORKLOADS) + " |")
    lines += ["", "| Measure | Value |", "|---|---|", f"| Time to mount | {_cell(result['mount_ms'], ' ms')} |"]
    lines += [f"| First byte, {TITLES[way].lower()} | {_cell(v, ' ms')} |" for way, v in result["first_byte_ms"].items()]
    lines += [f"| Random 4 KiB read, {TITLES[way].lower()} | {_cell(v, ' ms')} |" for way, v in result["random_4k_ms"].items()]
    lines += [f"| Small files per second, {count} readers | {_cell(v)} |" for count, v in result["files_per_s"].items()]
    for key, title in USED.items():
        value = (result.get("runtime") or {}).get(key)
        lines.append(f"| {title} | {'not measured' if value is None else f'{value:g}'} |")
    lines += [f"| `av {name}` with the Driver idle | {_cell(v, ' ms')} |" for name, v in result["idle_av_ms"].items()]
    if result.get("paths"):
        lines += ["", "| Reading part of the data, empty cache | Seconds | Fetched, MB |", "|---|---|---|"]
        lines += [f"| {name} | {_cell(v['seconds'])} | {_cell(v['fetched_mb'])} |" for name, v in result["paths"].items()]
    return "\n".join(lines) + "\n"


def over_budget(result: dict[str, Any], budgets: dict[str, float]) -> list[str]:
    """`*_ms` budgets are upper limits, `*_share_of_local` lower ones."""
    measured = {"mount_ms": (result["mount_ms"] or {}).get("median"),
                "idle_version_ms": result["idle_av_ms"]["version"]["median"],
                "idle_status_ms": result["idle_av_ms"]["status"]["median"]}
    local = result["throughput_mb_s"]["large"]["local"]["median"]
    for way in ("mount_warm", "mount_cold"):
        entry = result["throughput_mb_s"]["large"].get(way)
        measured[f"{way}_share_of_local"] = None if entry is None else entry["median"] / local
    wrong = []
    for name, limit in budgets.items():
        value = measured.get(name)
        if value is None:
            continue
        if (value < limit) if name.endswith("_share_of_local") else (value > limit):
            wrong.append(f"{name}: {value:.3g}, budget {limit:g}")
    return wrong
