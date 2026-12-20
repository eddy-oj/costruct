from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, Sequence
from typing import Any

from .types import INTENT_KEY_SET, IntentDecision, IntentKey


RouterFallback = Callable[
    [str, tuple[IntentDecision, ...]],
    Awaitable[Sequence[IntentDecision | dict[str, Any]]],
]


class RouterConfigurationError(RuntimeError):
    """Provider admission/resolution failed and must not become a generic route."""


INTENT_PATTERNS: dict[IntentKey, tuple[str, ...]] = {
    "org_chart": (
        r"\borg\s*chart\b",
        r"\borgani[sz]ational chart\b",
        r"\borgani[sz]ation(?:al)? structure\b",
        r"\bcompany structure\b",
        r"\breporting (?:hierarchy|structure|lines?)\b",
        r"\broles?\s+(?:and|&)\s+responsibilit",
        r"\brole(?: group)?\s+['\"]",
    ),
    "bpmn": (
        r"\bbpmn\b",
        r"\bbpmn(?:container|lane|task|gateway|start(?:event)?|end(?:event)?|intermediate(?:event)?|dataobject|annotation|flow)\b",
        r"\bprocess map\b",
        r"\bprocess(?:es)?\b",
        r"\bworkflow\b",
        r"\bswimlane\b",
        r"\bprocess diagram\b",
    ),
    "timeline": (
        r"\btimeline\b",
        r"\bgantt\b",
        r"\bmilestones?\b",
        r"\bschedule\b",
        r"\bdeadlines?\b",
    ),
    "dbml": (
        r"\bdbml\b",
        r"\bdatabase schema\b",
        r"\bdata model\b",
        r"\berd\b",
        r"\btables?\b",
    ),
    "docs": (
        r"\bdocumentation\b",
        r"\bwrite docs?\b",
        r"\b(?:runbook|handbook|playbook|manual)\b",
        r"\b(?:onboarding|implementation|operations?|incident[- ]response) guide\b",
        r"\b(?:policy|procedure) document\b",
        r"\bdescribe\b",
        r"\bsummary\b",
        r"\bnotes?\b",
    ),
    "generic_canvas": (
        r"\bcanvas\b",
        r"\bdiagram\b",
        r"\bflowchart\b",
        r"\bapplication architecture\b",
        r"\bsystem architecture(?: diagram)?\b",
        r"\b(?:customer|user|service|support)[- ]journey (?:map|diagram)\b",
        r"\bjourney (?:map|diagram)\b",
        r"\bdraw\b",
        r"\bplace\b",
        r"\bnodes?\b",
        r"\binventory[- ]backed\b",
        r"\bmodel objects?\b",
        r"\bboards?\b.*\bfolders?\b",
        r"\bfolders?\b.*\bboards?\b",
    ),
}

CANVAS_LAYOUT_REFINEMENT_PATTERN = (
    r"\b(?:rearrange|prettify|beautif(?:y|ul)?|aesthetic(?:ally)?|pleasing|"
    r"tidy(?:\s+up)?|cleaner|readable|align|spacing|layout)\b"
)
MUTATION_VERB_PATTERN = (
    r"\b(?:create|make|build|draw|generate|add|put|insert|append|populate|start|"
    r"update|change|adjust|edit|modify|revise|amend|fix|correct|repair|move|"
    r"rename|delete|remove|drop|detach|attach|connect|disconnect|merge|split|"
    r"replace|clear|clean(?:\s+up)?|rearrange|prettify|tidy|align|layout)\b"
)
CORRECTION_ASSERTION_PATTERN = (
    r"\b(?:shouldn['’]?t|doesn['’]?t|don['’]?t|mustn['’]?t|isn['’]?t|"
    r"aren['’]?t|can(?:not|['’]?t)|wrong|incorrect|missing|duplicate(?:d)?|"
    r"orphaned|unconnected|loose|floating)\b"
)
DOCUMENTATION_WRITE_PATTERN = r"\bdocument\s+(?:this|that|the|our|my|an?)\b"
EXPLICIT_DOCUMENT_ARTIFACT_PATTERN = (
    r"\b(?:docs?|documentation|runbook|handbook|playbook|manual)\b|"
    r"\b(?:onboarding|implementation|operations?|incident[- ]response) guide\b|"
    r"\b(?:policy|procedure) document\b"
)


class IntentRouter:
    """Deterministic-first six-domain router with a bounded model fallback."""

    def __init__(self, fallback: RouterFallback | None = None, *, max_intents: int = 4) -> None:
        self.fallback = fallback
        self.max_intents = min(4, max(1, max_intents))

    async def route(self, goal: str) -> tuple[list[IntentDecision], dict[str, Any]]:
        deterministic = self.deterministic_route(goal)
        explicit_keys = {item.key for item in deterministic}
        # An explicit overflow is already fully knowable without a provider
        # call. Preserve the entire route in metadata and let the runtime
        # choose the mode-specific safe boundary without billing for a router.
        if len(deterministic) > self.max_intents:
            return self._bounded_route(
                deterministic,
                mode="deterministic_overflow",
                model_called=False,
                explicit_keys=explicit_keys,
            )
        if len(deterministic) == 1 and deterministic[0].confidence >= 0.85:
            return self._bounded_route(
                deterministic,
                mode="deterministic",
                model_called=False,
                explicit_keys=explicit_keys,
            )
        if not deterministic and not self.looks_like_write(goal):
            return self._bounded_route(
                [],
                mode="deterministic_read_only",
                model_called=False,
                explicit_keys=explicit_keys,
            )
        if self.fallback is not None:
            try:
                raw_routed = await self.fallback(goal, tuple(deterministic))
                routed = self._parse_fallback(raw_routed)
                if routed:
                    merged = self._merge_required_deterministic(goal, deterministic, routed)
                    return self._bounded_route(
                        merged,
                        mode="model",
                        model_called=True,
                        explicit_keys=explicit_keys,
                    )
            except RouterConfigurationError:
                raise
            except Exception:
                # Routing must fail closed to a deterministic, auditable choice.
                pass
        if deterministic:
            return self._bounded_route(
                deterministic,
                mode="deterministic_after_model_fallback" if self.fallback else "deterministic",
                model_called=self.fallback is not None,
                explicit_keys=explicit_keys,
            )
        return self._bounded_route(
            [],
            mode="safe_read_only_fallback",
            model_called=self.fallback is not None,
            explicit_keys=explicit_keys,
        )

    def _bounded_route(
        self,
        decisions: Sequence[IntentDecision],
        *,
        mode: str,
        model_called: bool,
        explicit_keys: set[IntentKey],
    ) -> tuple[list[IntentDecision], dict[str, Any]]:
        ordered: list[IntentDecision] = []
        seen: set[IntentKey] = set()
        for decision in decisions:
            if decision.key in seen:
                continue
            seen.add(decision.key)
            ordered.append(decision)
        selected = ordered[: self.max_intents]
        omitted = ordered[self.max_intents :]
        return selected, {
            "mode": mode,
            "model_called": model_called,
            "max_intents": self.max_intents,
            "truncated": bool(omitted),
            "detected_domains": [item.key for item in ordered],
            "selected_domains": [item.key for item in selected],
            "omitted_domains": [item.key for item in omitted],
            "omitted_explicit_domains": [
                item.key for item in omitted if item.key in explicit_keys
            ],
            "detected_intents": [item.to_dict() for item in ordered],
            "selected_intents": [item.to_dict() for item in selected],
            "omitted_intents": [item.to_dict() for item in omitted],
        }

    @classmethod
    def deterministic_route(cls, goal: str) -> list[IntentDecision]:
        text = (goal or "").lower()
        semantic_domains = {"org_chart", "bpmn", "timeline", "dbml"}
        explicit_semantic = any(
            re.search(pattern, text)
            for key, patterns in INTENT_PATTERNS.items()
            if key in semantic_domains
            for pattern in patterns
        )
        structural_write = bool(re.search(
            r"\b(?:create|build|make|add|rename|delete|remove)\b", text, re.I
        ))
        if re.search(CANVAS_LAYOUT_REFINEMENT_PATTERN, text) and not (
            explicit_semantic and structural_write
        ):
            return [IntentDecision(
                "generic_canvas", 0.92, "Matched whole-canvas layout or refinement language."
            )]

        decisions: list[IntentDecision] = []
        for key, patterns in INTENT_PATTERNS.items():
            matches = [pattern for pattern in patterns if re.search(pattern, text)]
            if not matches:
                continue
            explicit_generic = key == "generic_canvas" and cls.has_explicit_generic_request(text)
            explicit_document = key == "docs" and bool(
                re.search(EXPLICIT_DOCUMENT_ARTIFACT_PATTERN, text, re.I)
            )
            if key == "docs" and not explicit_document:
                continue
            confidence = 0.9 if key in semantic_domains or explicit_generic or explicit_document else 0.75
            decisions.append(IntentDecision(
                key, confidence, f"Matched {len(matches)} deterministic keyword(s)."
            ))
        if any(item.key in semantic_domains for item in decisions) and not cls.has_explicit_generic_request(text):
            decisions = [item for item in decisions if item.key != "generic_canvas"]
        return decisions

    @staticmethod
    def has_explicit_generic_request(goal: str) -> bool:
        return bool(re.search(
            r"\b(?:inventory[- ]backed|model objects?|generic objects?|create (?:a )?folder|"
            r"boards?.*folders?|folders?.*boards?|"
            r"application architecture|system architecture(?: diagram)?|"
            r"(?:customer|user|service|support)[- ]journey (?:map|diagram)|journey (?:map|diagram))\b",
            goal or "",
            re.I,
        ))

    @classmethod
    def looks_like_write(cls, goal: str) -> bool:
        text = goal or ""
        if re.search(MUTATION_VERB_PATTERN, text, re.I) or re.search(DOCUMENTATION_WRITE_PATTERN, text, re.I):
            return True
        has_domain = any(
            re.search(pattern, text, re.I)
            for patterns in INTENT_PATTERNS.values()
            for pattern in patterns
        )
        return bool(has_domain and re.search(CORRECTION_ASSERTION_PATTERN, text, re.I))

    @classmethod
    def _merge_required_deterministic(
        cls,
        goal: str,
        deterministic: Sequence[IntentDecision],
        routed: Sequence[IntentDecision],
    ) -> list[IntentDecision]:
        merged = list(routed)
        seen = {item.key for item in merged}
        explicit_generic = cls.has_explicit_generic_request(goal)
        for item in deterministic:
            required = item.confidence >= 0.85 or (
                item.key == "generic_canvas" and explicit_generic
            )
            if required and item.key not in seen:
                merged.append(item)
                seen.add(item.key)
        return merged

    @staticmethod
    def _parse_fallback(
        values: Sequence[IntentDecision | dict[str, Any]],
    ) -> list[IntentDecision]:
        decisions: list[IntentDecision] = []
        seen: set[IntentKey] = set()
        for value in values:
            try:
                decision = value if isinstance(value, IntentDecision) else IntentDecision.from_dict(value)
            except (TypeError, ValueError):
                continue
            if decision.key not in INTENT_KEY_SET or decision.key in seen:
                continue
            seen.add(decision.key)
            decisions.append(decision)
        return decisions
