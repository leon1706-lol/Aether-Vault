"""The Grafana dashboard and Prometheus rules name only metrics the server writes."""
from __future__ import annotations

import json
import re
from pathlib import Path

import yaml

from python.av_server import metrics

ROOT = Path(__file__).resolve().parents[1] / "integrations"
_NAME = re.compile(r"\bav_[a-z0-9_]+")


def written() -> set[str]:
    metrics.record_request("GET", "/x", 200, 0.01, "t")
    text = metrics.render_prometheus_text(
        webhook_queue_depth=1, process_rss_bytes=1,
        migration={"jobs": {"failed": 1}, "workers": 1, "waiting_seconds": 2, "conflicts": 0})
    metrics.reset()
    return set(_NAME.findall(text))


def test_dashboard_and_rules_use_real_metrics():
    dashboard = json.loads((ROOT / "grafana" / "aether-vault.json").read_text(encoding="utf-8"))
    rules = yaml.safe_load((ROOT / "prometheus" / "alerts.yml").read_text(encoding="utf-8"))
    used = [target["expr"] for panel in dashboard["panels"] for target in panel.get("targets", [])]
    used += [rule["expr"] for group in rules["groups"] for rule in group["rules"]]
    assert len(rules["groups"][0]["rules"]) == 3 and len(used) == 11
    assert {name for expr in used for name in _NAME.findall(expr)} - written() == set()


def test_every_migration_state_has_a_line():
    text = metrics.render_prometheus_text(migration={"jobs": {}, "workers": 0, "waiting_seconds": 0, "conflicts": 0})
    assert all(f'state="{state}"}} 0' in text for state in metrics.MIGRATION_STATES)
