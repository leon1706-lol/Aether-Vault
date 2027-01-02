"""Addresses, the benchmark, serving models and metrics."""
from __future__ import annotations

import json
import os
from pathlib import Path

from av_core.errors import AVError

from .. import contracts
from .driver_common import api


def benchmark(request: contracts.DriverBenchmark, context) -> dict:
    """`context.extra["say"]` hears the progress lines."""
    api(context)
    from av_driver.bench import report, run

    say = context.extra.get("say") or (lambda _text: None)
    result = run.benchmark(request.quick, request.runs, say, request.plan_data)
    table = report.markdown(result)
    for path, text in ((request.save_json, json.dumps(result, indent=2, sort_keys=True) + "\n"),
                       (request.markdown_path, table)):
        if path:
            with open(path, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(text)
    wrong = []
    if request.budgets:
        with open(request.budgets, encoding="utf-8") as handle:
            wrong = report.over_budget(result, json.load(handle)["budgets"])
    if wrong:
        raise AVError("validation", "over budget: " + "; ".join(wrong))
    return {"result": result, "table": table}


def _opened(context, request):
    return api(context).open_address(request.url, request.repo, request.ref, request.require_pinned)


def resolve_address(request: contracts.AddressLookup, context) -> dict:
    with _opened(context, request) as opened:
        return opened.to_dict()


def open_address(request: contracts.AddressOpen, context) -> dict | None:
    """Without a target the verified bytes go to `context.extra["stream"]` and there is no answer to show."""
    with _opened(context, request) as opened:
        if request.target is None:
            out = context.extra["stream"]()
            content = opened.read() if opened.address.tensor or opened.entry is None else None
            for block in [content] if content is not None else opened.version.blocks(opened.entry):
                out.write(block)
            return None
        written = opened.save(Path(request.target))
        return {**opened.to_dict(), "output": os.path.abspath(request.target), "written": written}


def _control(context):
    api(context)
    from av_driver.accel import control

    return control


def models(request: contracts.Nothing, context) -> dict:
    return {"sessions": _control(context).sessions()}


def switch_model(request: contracts.ModelSwitch, context) -> dict:
    return _control(context).ask(request.session, {"do": "switch", "ref": request.ref})


def release_model(request: contracts.DriverNamed, context) -> dict:
    return _control(context).ask(request.name, {"do": "release"})


def metrics(request: contracts.Nothing, context) -> dict:
    return api(context).metrics(None, False)


def set_metrics(request: contracts.MetricsSetting, context) -> dict:
    if request.listen and request.off:
        raise AVError("validation", "--listen and --off exclude each other")
    return api(context).metrics(request.listen, request.off)
