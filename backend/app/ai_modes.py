from __future__ import annotations

from typing import Any


CANONICAL_AI_MODES = ("advisor", "plan", "agent", "goal")
READ_ONLY_AI_MODES = frozenset({"advisor", "plan"})
LEGACY_MODE_ALIASES = {"guided": "plan", "planning": "plan"}


def normalize_ai_mode_alias(value: Any) -> str:
    clean = str(value or "").strip().lower()
    return LEGACY_MODE_ALIASES.get(clean, clean)


def normalize_ai_mode_aliases(values: Any) -> Any:
    if not isinstance(values, (list, tuple)):
        return values
    return [normalize_ai_mode_alias(value) for value in values]


def canonical_ai_mode(value: Any, *, default: str = "plan") -> str:
    canonical = normalize_ai_mode_alias(value)
    return canonical if canonical in CANONICAL_AI_MODES else default


def canonical_ai_modes(values: Any, *, default: tuple[str, ...] = CANONICAL_AI_MODES) -> list[str]:
    source = values if isinstance(values, (list, tuple)) else default
    result: list[str] = []
    for value in source:
        mode = canonical_ai_mode(value, default="")
        if mode and mode not in result:
            result.append(mode)
    return result or ["advisor"]
