"""Deterministic adaptive BPMN lane-header layout shared by previews and exports."""

from __future__ import annotations

from dataclasses import dataclass

MIN_WIDTH = 74.0
MAX_WIDTH = 120.0
DEFAULT_FONT_SIZE = 16
MIN_FONT_SIZE = 12
MAX_LINES = 3


@dataclass(frozen=True, slots=True)
class LaneHeaderLayout:
    width: float
    font_size: int
    lines: tuple[str, ...]
    truncated: bool


@dataclass(frozen=True, slots=True)
class LaneHeaderBand:
    x: float
    width: float

    @property
    def right(self) -> float:
        return self.x + self.width


def measure_title(text: str, font_size: int) -> float:
    def character_width(character: str) -> float:
        if character.isspace() or character in "ilI1|.,:;'`!":
            return font_size * 0.32
        if character in "MW@#%&":
            return font_size * 0.88
        if character.isascii() and character.isupper():
            return font_size * 0.68
        return font_size * 0.54

    return sum(character_width(character) for character in text)


def _split_token(token: str, available: float, font_size: int) -> list[str]:
    parts: list[str] = []
    part = ""
    for character in token:
        if part and measure_title(part + character, font_size) > available:
            parts.append(part)
            part = character
        else:
            part += character
    if part:
        parts.append(part)
    return parts


def _wrap_title(title: str, available: float, font_size: int) -> list[str]:
    lines: list[str] = []
    line = ""
    for token in (
        item for source in title.split() for item in _split_token(source, available, font_size)
    ):
        candidate = f"{line} {token}" if line else token
        if line and measure_title(candidate, font_size) > available:
            lines.append(line)
            line = token
        else:
            line = candidate
    if line:
        lines.append(line)
    return lines


def _ellipsize(text: str, available: float, font_size: int) -> str:
    result = text
    while result and measure_title(result + "…", font_size) > available:
        result = result[:-1].rstrip()
    return result + "…"


def lane_header_layout(title: str, rail_length: float) -> LaneHeaderLayout:
    normalized = title.strip() or "Lane"
    available = max(24.0, rail_length - 24.0)
    for font_size in range(DEFAULT_FONT_SIZE, MIN_FONT_SIZE - 1, -1):
        lines = _wrap_title(normalized, available, font_size)
        if len(lines) <= MAX_LINES:
            return LaneHeaderLayout(
                width=min(
                    MAX_WIDTH,
                    max(MIN_WIDTH, float(int(24 + len(lines) * font_size * 1.25 + 0.9999))),
                ),
                font_size=font_size,
                lines=tuple(lines),
                truncated=False,
            )
    font_size = MIN_FONT_SIZE
    lines = _wrap_title(normalized, available, font_size)
    retained = lines[:MAX_LINES]
    retained[MAX_LINES - 1] = _ellipsize(
        " ".join(lines[MAX_LINES - 1 :]), available, font_size
    )
    return LaneHeaderLayout(MAX_WIDTH, font_size, tuple(retained), True)


def lane_header_band(node: dict, by_id: dict[str, dict]) -> LaneHeaderBand:
    """Place nested lane rails after their complete ancestor header bands."""

    chain: list[dict] = []
    seen: set[str] = set()
    current: dict | None = node
    while current and current.get("node_type") == "bpmnLane":
        identity = str(current.get("id") or "")
        if identity in seen:
            break
        seen.add(identity)
        chain.append(current)
        current = by_id.get(str(current.get("parent_node_id") or ""))

    previous_right = float("-inf")
    result = LaneHeaderBand(float(node.get("x") or 0), MIN_WIDTH)
    for lane in reversed(chain):
        x = float(lane.get("x") or 0)
        width = float(lane.get("width") or 0)
        height = float(lane.get("height") or 0)
        title = str((lane.get("label") or {}).get("text") or "Lane")
        desired_width = min(width, lane_header_layout(title, height).width)
        left = max(x, previous_right)
        band_width = min(desired_width, max(1.0, x + width - left))
        result = LaneHeaderBand(left, band_width)
        previous_right = result.right
    return result
