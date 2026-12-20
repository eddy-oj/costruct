from __future__ import annotations

import json
from pathlib import Path

from app.bpmn.lane_header import lane_header_layout


def test_server_lane_header_layout_matches_shared_golden_vectors() -> None:
    path = Path(__file__).parents[2] / "test-fixtures/bpmn-lane-header-layout-v1.json"
    vectors = json.loads(path.read_text(encoding="utf-8"))
    for vector in vectors:
        actual = lane_header_layout(vector["title"], vector["railLength"])
        assert {
            "width": actual.width,
            "fontSize": actual.font_size,
            "lines": list(actual.lines),
            "truncated": actual.truncated,
        } == vector["expected"]
