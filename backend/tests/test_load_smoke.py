import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))

from scripts.load_smoke import Sample, percentile, summary


def test_percentile_interpolates_a_bounded_sample() -> None:
    assert percentile([10, 20, 30, 40, 50], 0.95) == 48
    assert percentile([], 0.95) == 0


def test_summary_counts_http_and_transport_failures() -> None:
    result = summary([
        Sample("read", 200, 10),
        Sample("read", 503, 20, "unavailable"),
        Sample("read", 0, 30, "timeout"),
    ])
    assert result["requests"] == 3
    assert result["failures"] == 2
    assert result["error_rate"] == 2 / 3
    assert result["median_ms"] == 20
