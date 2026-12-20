from __future__ import annotations

from pathlib import Path

import yaml


RULES_PATH = Path(__file__).parents[2] / "ops" / "prometheus" / "costruct.rules.yml"


def test_prometheus_alert_rules_are_bounded_and_actionable():
    document = yaml.safe_load(RULES_PATH.read_text(encoding="utf-8"))
    rules = [rule for group in document["groups"] for rule in group["rules"]]
    names = [rule["alert"] for rule in rules]

    assert len(names) == len(set(names))
    assert {
        "CostructApiUnavailable",
        "CostructHighApiErrorRate",
        "CostructHighApiLatency",
        "CostructAuthenticationAbuseSpike",
        "CostructAgentQueueWithoutCapacity",
        "CostructBillingReconciliationFailed",
        "CostructRealtimeDegraded",
    }.issubset(names)
    for rule in rules:
        assert isinstance(rule["expr"], str) and rule["expr"].strip()
        assert rule["for"]
        assert rule["labels"]["severity"] in {"warning", "critical"}
        assert rule["annotations"]["summary"]
        assert rule["annotations"]["runbook_url"].startswith("https://costruct.example.com/runbooks/")
        for forbidden_label in ("user_id", "project_id", "email", "request_id", "url"):
            assert forbidden_label not in rule.get("labels", {})
