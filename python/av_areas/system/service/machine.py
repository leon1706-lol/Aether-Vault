"""What this machine can do and which performance profile suits it. The work lives in the engine."""
from __future__ import annotations

import json

from av_core.errors import AVError
from av_engine import machine, perfprofile

from .. import contracts


def show(request: contracts.Nothing, context) -> dict:
    facts = machine.detect_hardware()
    return {**facts, "class": machine.hardware_class(facts), "hints": machine.hardware_hints(facts)}


def verify(request: contracts.VerifyHardware, context) -> dict:
    checks = machine.verify_hardware(cpu_only=request.cpu_only, quick=request.quick)
    failed = [c for c in checks if c["status"] == "fail"]
    report = None
    if request.save:
        path = machine.hardware_report_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"checks": checks, "ok": not failed}, indent=1), encoding="utf-8", newline="\n")
        report = str(path)
    if failed:
        raise AVError("validation", f"{len(failed)} check(s) failed: "
                      + "; ".join(f"{c['name']}: {c['detail']}" for c in failed), {"checks": checks, "report": report})
    return {"checks": checks, "ok": True, "report": report}


def profile(request: contracts.Profile, context) -> dict:
    path = str(perfprofile._config_path())
    if request.name:
        path = str(perfprofile.set_profile(request.name))
    active = perfprofile.active_profile_name()
    return {"active": active, "values": perfprofile.PROFILES[active], "profiles": list(perfprofile.PROFILE_NAMES),
            "config": path, "set": bool(request.name)}
