from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any, Literal, cast

from .types import INTENT_KEY_SET, IntentKey


TurnAction = Literal["answer", "mutate", "plan", "clarify", "goal_control"]
TurnRelation = Literal[
    "new_request",
    "follow_up",
    "explain_failure",
    "locate_result",
    "repair",
    "feedback",
]
TargetSource = Literal["selection", "current_board", "previous_artifact", "explicit"]

TURN_ACTIONS = frozenset({"answer", "mutate", "plan", "clarify", "goal_control"})
TURN_RELATIONS = frozenset({
    "new_request", "follow_up", "explain_failure", "locate_result", "repair", "feedback",
})
TARGET_SOURCES = frozenset({"selection", "current_board", "previous_artifact", "explicit"})
MUTATION_CONFIDENCE_THRESHOLD = 0.8

REASON_CODES = frozenset({
    "OBVIOUS_QUESTION",
    "EXPLAIN_PREVIOUS_FAILURE",
    "LOCATE_PREVIOUS_RESULT",
    "CHECK_PREVIOUS_OUTCOME",
    "EXPLICIT_DOMAIN_MUTATION",
    "EXPLICIT_DOCUMENT_ARTIFACT",
    "EXPLICIT_PLANNING_REQUEST",
    "EXPLICIT_GOAL_CONTROL",
    "MODE_REQUIRES_AGENT",
    "PLAN_MODE_CHANGE_REQUEST",
    "UNSUPPORTED_APPEARANCE_MUTATION",
    "MODEL_CLASSIFICATION",
    "MODEL_LOW_CONFIDENCE",
    "MODEL_MALFORMED",
    "ROUTER_UNAVAILABLE",
    "MUTATION_TARGET_UNRESOLVED",
    "MUTATION_DOMAIN_UNRESOLVED",
    "DOCS_NOT_EXPLICIT",
})

_MUTATION_PATTERN = re.compile(
    r"\b(?:create|make|build|draw|generate|add|put|place|organize|organise|insert|append|populate|start|update|change|"
    r"adjust|edit|modify|revise|amend|fix|correct|repair|move|rename|delete|remove|drop|"
    r"detach|attach|connect|disconnect|merge|split|replace|clear|rearrange|tidy|align|set|"
    r"group|sort|file|categorize|categorise|classify|"
    r"document|write)\b",
    re.I,
)
_QUESTION_PREFIX = re.compile(
    r"^\s*(?:what(?:['’]?s)?|why|where|when|who|how|which|did|does|do|is|are|was|were|can|could|"
    r"would|will|should|has|have)\b",
    re.I,
)
_PLANNING_PATTERN = re.compile(
    r"\b(?:make|create|produce|draft|give me|show me|outline|write)?\s*(?:a\s+)?"
    r"(?:structured\s+)?(?:plan|implementation plan|roadmap|steps|approach)\b|"
    r"\bhow (?:would|should|could) (?:we|i|you)\b",
    re.I,
)
_ACCEPTED_PLAN_IMPLEMENTATION_PATTERN = re.compile(
    r"^\s*(?:please\s+)?implement\s+the\s+accepted\s+plan[.!]?\s*$",
    re.I,
)
_GOAL_CONTROL_PATTERN = re.compile(
    r"^\s*(?:please\s+)?(?P<verb>pause|resume|continue|cancel|stop)(?:\s+(?:the\s+)?goal)?[.!]?\s*$",
    re.I,
)
_EXPLICIT_DOCUMENT_PATTERN = re.compile(
    r"\b(?:document|documentation|runbook|handbook|playbook|manual|report|brief|memo)\b|"
    r"\b(?:onboarding|implementation|operations?|incident[- ]response) guide\b|"
    r"\b(?:policy|procedure) document\b",
    re.I,
)
_DOMAIN_PATTERNS: dict[IntentKey, tuple[re.Pattern[str], ...]] = {
    "bpmn": tuple(re.compile(value, re.I) for value in (
        r"\bbpmn\b", r"\bprocess map\b", r"\bprocess diagram\b", r"\bswimlane\b", r"\bworkflow\b",
    )),
    "org_chart": tuple(re.compile(value, re.I) for value in (
        r"\borg\s*chart\b", r"\borgani[sz]ational chart\b", r"\borgani[sz]ation(?:al)? structure\b",
        r"\bcompany structure\b", r"\breporting (?:hierarchy|structure|lines?)\b",
    )),
    "dbml": tuple(re.compile(value, re.I) for value in (
        r"\bdbml\b", r"\bdatabase schema\b", r"\bdata model\b", r"\berd\b",
    )),
    "timeline": tuple(re.compile(value, re.I) for value in (
        r"\btimeline\b", r"\bgantt\b", r"\bmilestones?\b", r"\bschedule\b",
    )),
    "generic_canvas": tuple(re.compile(value, re.I) for value in (
        r"\bcanvas\b", r"\bflowchart\b", r"\b(?:application|system) architecture(?: diagram)?\b", r"\bjourney (?:map|diagram)\b",
        r"\bboards?\b.*\bfolders?\b", r"\bfolders?\b.*\bboards?\b",
    )),
}

_ITEM_FOLDER_ITEM_PATTERN = re.compile(
    r"\b(?:items?|itmes?|itmems?|model objects?|reusable (?:items?|objects?)|artifacts?)\b",
    re.I,
)
_ITEM_FOLDER_LOCATION_PATTERN = re.compile(r"\b(?:project\s+)?explorer\b", re.I)
_ITEM_FOLDER_FOLDER_PATTERN = re.compile(r"\bfolders?\b", re.I)


def item_folder_organization_request(message: str) -> bool:
    """Return whether a turn explicitly concerns Explorer item folders."""
    text = message or ""
    return bool(
        _ITEM_FOLDER_ITEM_PATTERN.search(text)
        and _ITEM_FOLDER_FOLDER_PATTERN.search(text)
        and (
            _ITEM_FOLDER_LOCATION_PATTERN.search(text)
            or re.search(r"\bmodel objects?\b", text, re.I)
            or re.search(r"\breusable (?:items?|objects?)\b", text, re.I)
        )
    )


@dataclass(frozen=True, slots=True)
class TurnRouteDecision:
    action: TurnAction
    relation: TurnRelation
    domains: tuple[IntentKey, ...] = ()
    target_source: TargetSource = "explicit"
    confidence: float = 1.0
    reason_code: str = "MODEL_CLASSIFICATION"

    def to_dict(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "relation": self.relation,
            "domains": list(self.domains),
            "target_source": self.target_source,
            "confidence": max(0.0, min(1.0, float(self.confidence))),
            "reason_code": self.reason_code,
        }

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "TurnRouteDecision":
        if not isinstance(value, dict):
            raise ValueError("Turn route must be an object")
        action = str(value.get("action") or "").strip()
        relation = str(value.get("relation") or "").strip()
        target_source = str(value.get("target_source") or "").strip()
        reason_code = str(value.get("reason_code") or "").strip()
        if action not in TURN_ACTIONS:
            raise ValueError("Turn route action is invalid")
        if relation not in TURN_RELATIONS:
            raise ValueError("Turn route relation is invalid")
        if target_source not in TARGET_SOURCES:
            raise ValueError("Turn route target source is invalid")
        if reason_code not in REASON_CODES:
            raise ValueError("Turn route reason code is invalid")
        try:
            confidence = float(value.get("confidence"))
        except (TypeError, ValueError, OverflowError) as error:
            raise ValueError("Turn route confidence is invalid") from error
        if not math.isfinite(confidence) or confidence < 0 or confidence > 1:
            raise ValueError("Turn route confidence is invalid")
        domains: list[IntentKey] = []
        raw_domains = value.get("domains")
        if not isinstance(raw_domains, list):
            raise ValueError("Turn route domains must be a list")
        for raw_domain in raw_domains:
            domain = str(raw_domain or "").strip()
            if domain not in INTENT_KEY_SET:
                raise ValueError("Turn route domain is invalid")
            typed_domain = cast(IntentKey, domain)
            if typed_domain not in domains:
                domains.append(typed_domain)
        return cls(
            action=cast(TurnAction, action),
            relation=cast(TurnRelation, relation),
            domains=tuple(domains),
            target_source=cast(TargetSource, target_source),
            confidence=confidence,
            reason_code=reason_code,
        )


def explicit_document_artifact_request(message: str) -> bool:
    return bool(_EXPLICIT_DOCUMENT_PATTERN.search(message or ""))


def explicit_domains(message: str) -> tuple[IntentKey, ...]:
    text = message or ""
    detected: set[IntentKey] = set()
    for domain, patterns in _DOMAIN_PATTERNS.items():
        if any(pattern.search(text) for pattern in patterns):
            detected.add(domain)
    if explicit_document_artifact_request(text):
        detected.add("docs")
    if item_folder_organization_request(text):
        detected.add("generic_canvas")
    return tuple(
        domain
        for domain in ("org_chart", "bpmn", "timeline", "dbml", "docs", "generic_canvas")
        if domain in detected
    )


def _target_source(message: str, previous: dict[str, Any]) -> TargetSource:
    text = message.casefold()
    if re.search(r"\b(?:that|it|previous|preceding|last|created)\b", text) and previous.get("applied_artifact"):
        return "previous_artifact"
    if re.search(r"\b(?:selected|selection|these|those)\b", text):
        return "selection"
    if re.search(r"\b(?:board named|board called|on board|in board)\b", text):
        return "explicit"
    return "current_board"


def deterministic_turn_gate(
    message: str,
    *,
    mode: str,
    previous: dict[str, Any] | None = None,
) -> TurnRouteDecision | None:
    """Classify obvious turns without a provider call; return None when ambiguity is useful."""
    text = (message or "").strip()
    folded = text.casefold()
    previous = previous or {}
    target_source = _target_source(text, previous)

    if _GOAL_CONTROL_PATTERN.search(text):
        return TurnRouteDecision(
            "goal_control", "follow_up", (), "explicit", 1.0, "EXPLICIT_GOAL_CONTROL"
        )
    if re.search(r"\bwhere (?:was|did|is|are).*(?:created|put|saved|made)|\bwhere was it created\b", folded):
        return TurnRouteDecision(
            "answer", "locate_result", (), "previous_artifact", 1.0, "LOCATE_PREVIOUS_RESULT"
        )
    if re.search(r"\bwhat do you mean\b|\bwhy (?:did|didn['’]?t|was|were|can['’]?t|couldn['’]?t)\b", folded):
        return TurnRouteDecision(
            "answer", "explain_failure" if previous.get("failure_codes") or previous.get("validation_codes") else "follow_up",
            (), "previous_artifact", 1.0, "EXPLAIN_PREVIOUS_FAILURE",
        )
    if re.search(r"\bdid (?:it|that|this) (?:work|succeed|apply|finish)\b|\bwas (?:it|that|this) (?:created|applied|successful)\b", folded):
        return TurnRouteDecision(
            "answer", "follow_up", (), "previous_artifact", 1.0, "CHECK_PREVIOUS_OUTCOME"
        )

    domains = explicit_domains(text)
    mutation = bool(_MUTATION_PATTERN.search(text))
    # This exact command is emitted by the Plan card after the API has stored
    # the accepted plan on an Agent conversation. Let the worker's accepted-
    # plan path recover the authoritative domains from that persisted plan.
    # Treating the word "plan" here as a fresh planning request silently turns
    # the handoff back into a second read-only Plan run.
    if _ACCEPTED_PLAN_IMPLEMENTATION_PATTERN.fullmatch(text):
        return None
    if _PLANNING_PATTERN.search(text) and not (
        mutation and domains and not re.search(r"\bplan\b|\broadmap\b|\bapproach\b", folded)
    ):
        return TurnRouteDecision(
            "answer" if mode == "advisor" else "plan",
            "new_request", domains, target_source, 1.0, "EXPLICIT_PLANNING_REQUEST"
        )

    if mutation and domains:
        if mode == "advisor":
            return TurnRouteDecision(
                "answer", "new_request", domains, target_source, 1.0, "MODE_REQUIRES_AGENT"
            )
        if mode == "plan":
            return TurnRouteDecision(
                "plan", "new_request", domains, target_source, 1.0, "PLAN_MODE_CHANGE_REQUEST"
            )
        reason = "EXPLICIT_DOCUMENT_ARTIFACT" if domains == ("docs",) else "EXPLICIT_DOMAIN_MUTATION"
        return TurnRouteDecision("mutate", "new_request", domains, target_source, 1.0, reason)

    if mutation and previous.get("previous_domain") and re.search(
        r"\b(?:edge|connector|label|font|colour|color|white|black|style|appearance)\b", folded
    ):
        return TurnRouteDecision(
            "answer", "repair", (), "previous_artifact", 1.0, "UNSUPPORTED_APPEARANCE_MUTATION"
        )

    # Plan is already an explicit user choice. Even when the requested domain
    # is not yet identifiable, a change request in Plan mode must stay a plan
    # instead of asking the user to choose "Create plan" a second time.
    if mutation and mode == "plan":
        return TurnRouteDecision(
            "plan", "new_request", domains, target_source, 1.0, "PLAN_MODE_CHANGE_REQUEST"
        )

    if not mutation and (text.endswith("?") or _QUESTION_PREFIX.search(text)):
        return TurnRouteDecision(
            "answer", "follow_up" if previous.get("previous_request") else "new_request",
            domains, target_source, 1.0, "OBVIOUS_QUESTION",
        )
    return None


def safe_read_only_fallback(reason_code: str) -> TurnRouteDecision:
    if reason_code not in {"MODEL_LOW_CONFIDENCE", "MODEL_MALFORMED", "ROUTER_UNAVAILABLE"}:
        raise ValueError("Unsupported router fallback reason")
    return TurnRouteDecision("clarify", "follow_up", (), "explicit", 1.0, reason_code)


def router_failure_fallback(
    reason_code: str,
    *,
    mode: str,
    message: str,
    previous: dict[str, Any] | None = None,
) -> TurnRouteDecision:
    """Resolve a technical router failure without asking the user to pick a mode again."""
    if mode != "plan":
        return safe_read_only_fallback(reason_code)
    previous = previous or {}
    return TurnRouteDecision(
        "plan",
        "follow_up" if previous.get("previous_request") else "new_request",
        explicit_domains(message),
        _target_source(message, previous),
        1.0,
        reason_code,
    )


def enforce_turn_route(
    decision: TurnRouteDecision,
    *,
    mode: str,
    deterministic_action: TurnAction | None = None,
    target_resolvable: bool,
    document_explicit: bool,
) -> TurnRouteDecision:
    """Apply the server-owned mutation boundary independently of model output."""
    if mode == "plan" and decision.action == "clarify":
        return TurnRouteDecision(
            "plan", decision.relation, decision.domains, decision.target_source, 1.0, decision.reason_code
        )
    if deterministic_action in {"answer", "plan", "goal_control"} and decision.action == "mutate":
        return TurnRouteDecision(
            deterministic_action, decision.relation, (), decision.target_source, 1.0,
            "EXPLICIT_GOAL_CONTROL" if deterministic_action == "goal_control" else "OBVIOUS_QUESTION",
        )
    if decision.action != "mutate":
        return decision
    if mode == "advisor":
        return TurnRouteDecision(
            "answer", decision.relation, decision.domains, decision.target_source, 1.0, "MODE_REQUIRES_AGENT"
        )
    if mode == "plan":
        return TurnRouteDecision(
            "plan", decision.relation, decision.domains, decision.target_source, 1.0, "PLAN_MODE_CHANGE_REQUEST"
        )
    domains = tuple(domain for domain in decision.domains if domain != "docs" or document_explicit)
    if not domains:
        return TurnRouteDecision(
            "answer",
            decision.relation,
            (),
            decision.target_source,
            1.0,
            "DOCS_NOT_EXPLICIT" if "docs" in decision.domains else "MUTATION_DOMAIN_UNRESOLVED",
        )
    if decision.confidence < MUTATION_CONFIDENCE_THRESHOLD:
        return TurnRouteDecision(
            "answer", decision.relation, domains, decision.target_source, 1.0, "MODEL_LOW_CONFIDENCE"
        )
    if not target_resolvable:
        return TurnRouteDecision(
            "clarify", decision.relation, domains, decision.target_source, 1.0, "MUTATION_TARGET_UNRESOLVED"
        )
    return TurnRouteDecision(
        "mutate", decision.relation, domains, decision.target_source, decision.confidence, decision.reason_code
    )
