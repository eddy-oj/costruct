from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Literal, cast


IntentKey = Literal[
    "org_chart",
    "bpmn",
    "timeline",
    "docs",
    "generic_canvas",
    "dbml",
]

INTENT_KEYS: tuple[IntentKey, ...] = (
    "org_chart",
    "bpmn",
    "timeline",
    "docs",
    "generic_canvas",
    "dbml",
)
INTENT_KEY_SET = frozenset(INTENT_KEYS)
CHECKPOINT_VERSION = 1

BoardTargetKind = Literal["current_board", "existing_board", "new_board", "needs_input"]


@dataclass(frozen=True)
class BoardTargetDecision:
    kind: BoardTargetKind
    board_id: str | None = None
    board_name: str = ""
    previous_board_id: str | None = None
    previous_board_name: str = ""
    reason: str = ""
    evidence: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "board_id": self.board_id,
            "board_name": self.board_name[:200],
            "previous_board_id": self.previous_board_id,
            "previous_board_name": self.previous_board_name[:200],
            "reason": self.reason[:1000],
            "evidence": [item[:500] for item in self.evidence[:10]],
        }

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "BoardTargetDecision":
        kind = str(value.get("kind") or "current_board")
        if kind not in {"current_board", "existing_board", "new_board", "needs_input"}:
            raise ValueError(f"Unsupported board target kind: {kind}")
        return cls(
            kind=cast(BoardTargetKind, kind),
            board_id=str(value.get("board_id") or "").strip() or None,
            board_name=str(value.get("board_name") or "")[:200],
            previous_board_id=str(value.get("previous_board_id") or "").strip() or None,
            previous_board_name=str(value.get("previous_board_name") or "")[:200],
            reason=str(value.get("reason") or "")[:1000],
            evidence=tuple(str(item)[:500] for item in (value.get("evidence") or [])[:10]),
        )


def goal_digest(goal: str) -> str:
    return hashlib.sha256(goal.strip().encode("utf-8")).hexdigest()


def _intent_key(value: Any) -> IntentKey:
    key = str(value or "").strip()
    if key not in INTENT_KEY_SET:
        raise ValueError(f"Unsupported orchestration intent: {key or '<blank>'}")
    return cast(IntentKey, key)


@dataclass(frozen=True)
class IntentDecision:
    key: IntentKey
    confidence: float = 0.7
    reason: str = ""
    depends_on: tuple[IntentKey, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "confidence": max(0.0, min(1.0, float(self.confidence))),
            "reason": self.reason[:1000],
            "depends_on": list(self.depends_on),
        }

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> IntentDecision:
        key = _intent_key(value.get("key"))
        try:
            confidence = float(value.get("confidence", 0.7))
        except (TypeError, ValueError, OverflowError):
            confidence = 0.7
        dependencies: list[IntentKey] = []
        for raw_dependency in value.get("depends_on") or []:
            try:
                dependency = _intent_key(raw_dependency)
            except ValueError:
                continue
            if dependency != key and dependency not in dependencies:
                dependencies.append(dependency)
        return cls(
            key=key,
            confidence=max(0.0, min(1.0, confidence)),
            reason=str(value.get("reason") or "")[:1000],
            depends_on=tuple(dependencies),
        )


@dataclass(frozen=True)
class ContextPack:
    intent: IntentKey
    data: dict[str, Any]
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class OperationDraft:
    operation: str
    payload: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {"operation": self.operation, "payload": self.payload}

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> OperationDraft:
        operation = str(value.get("operation") or value.get("tool") or "").strip()
        payload = value.get("payload", value.get("arguments", {}))
        if not operation or not isinstance(payload, dict):
            raise ValueError("An orchestration operation requires a name and object payload")
        return cls(operation=operation, payload=dict(payload))


@dataclass(frozen=True)
class SpecialistDraft:
    intent: IntentKey
    summary: str = ""
    operations: tuple[OperationDraft, ...] = ()
    review_section: dict[str, Any] = field(default_factory=dict)
    diagnostics: dict[str, Any] = field(default_factory=dict)
    usage_reports: tuple[dict[str, Any], ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "intent": self.intent,
            "summary": self.summary[:1200],
            "operations": [operation.to_dict() for operation in self.operations],
            "review_section": self.review_section,
            "diagnostics": self.diagnostics,
            "usage_reports": list(self.usage_reports),
        }

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> SpecialistDraft:
        intent = _intent_key(value.get("intent"))
        operations: list[OperationDraft] = []
        for raw_operation in value.get("operations") or value.get("actions") or []:
            if not isinstance(raw_operation, dict):
                continue
            operations.append(OperationDraft.from_dict(raw_operation))
        usage_reports = tuple(
            dict(item)
            for item in (value.get("usage_reports") or [])
            if isinstance(item, dict)
        )
        return cls(
            intent=intent,
            summary=str(value.get("summary") or "")[:1200],
            operations=tuple(operations),
            review_section=(
                dict(value["review_section"])
                if isinstance(value.get("review_section"), dict)
                else {}
            ),
            diagnostics=(
                dict(value["diagnostics"])
                if isinstance(value.get("diagnostics"), dict)
                else {}
            ),
            usage_reports=usage_reports,
        )


@dataclass(frozen=True)
class SpecialistRequest:
    goal: str
    decision: IntentDecision
    context: ContextPack
    attempt: int
    validation_errors: tuple[str, ...] = ()


@dataclass(frozen=True)
class ComposedDraft:
    summary: str
    operations: tuple[OperationDraft, ...]
    review_sections: tuple[dict[str, Any], ...]
    diagnostics: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "summary": self.summary[:1200],
            "operations": [operation.to_dict() for operation in self.operations],
            "review_sections": list(self.review_sections),
            "diagnostics": self.diagnostics,
        }

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> ComposedDraft:
        return cls(
            summary=str(value.get("summary") or "")[:1200],
            operations=tuple(
                OperationDraft.from_dict(item)
                for item in (value.get("operations") or [])
                if isinstance(item, dict)
            ),
            review_sections=tuple(
                dict(item)
                for item in (value.get("review_sections") or [])
                if isinstance(item, dict)
            ),
            diagnostics=(
                dict(value["diagnostics"])
                if isinstance(value.get("diagnostics"), dict)
                else {}
            ),
        )


@dataclass
class SpecialistCheckpoint:
    status: Literal["pending", "running", "completed", "invalid"] = "pending"
    attempt: int = 0
    repair_count: int = 0
    draft: SpecialistDraft | None = None
    usage_reports: list[dict[str, Any]] = field(default_factory=list)
    validation_errors: tuple[str, ...] = ()
    error_type: str = ""
    error_message: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "attempt": self.attempt,
            "repair_count": self.repair_count,
            "draft": self.draft.to_dict() if self.draft else None,
            "usage_reports": [dict(report) for report in self.usage_reports],
            "validation_errors": list(self.validation_errors),
            "error_type": self.error_type[:160],
            "error_message": self.error_message[:600],
        }

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> SpecialistCheckpoint:
        status = str(value.get("status") or "pending")
        # A process may have died after persisting "running". Such a step is
        # deliberately claimable again while completed siblings remain durable.
        if status == "running":
            status = "pending"
        if status not in {"pending", "completed", "invalid"}:
            status = "pending"
        raw_draft = value.get("draft")
        draft = SpecialistDraft.from_dict(raw_draft) if isinstance(raw_draft, dict) else None
        raw_usage_reports = value.get("usage_reports")
        if isinstance(raw_usage_reports, list):
            usage_reports = [
                dict(item) for item in raw_usage_reports if isinstance(item, dict)
            ]
        else:
            # Version-one checkpoints created before cumulative usage was
            # explicit still preserve the last successful draft's evidence.
            usage_reports = [dict(item) for item in (draft.usage_reports if draft else ())]
        return cls(
            status=cast(Any, status),
            attempt=max(0, int(value.get("attempt") or 0)),
            repair_count=max(0, int(value.get("repair_count") or 0)),
            draft=draft,
            usage_reports=usage_reports,
            validation_errors=tuple(str(item)[:1000] for item in (value.get("validation_errors") or [])),
            error_type=str(value.get("error_type") or "")[:160],
            error_message=str(value.get("error_message") or "")[:600],
        )


@dataclass
class OrchestrationCheckpoint:
    goal_digest: str
    phase: Literal["new", "routed", "specialists", "composed"] = "new"
    intents: list[IntentDecision] = field(default_factory=list)
    router_metadata: dict[str, Any] = field(default_factory=dict)
    specialists: dict[IntentKey, SpecialistCheckpoint] = field(default_factory=dict)
    composed: ComposedDraft | None = None
    version: int = CHECKPOINT_VERSION

    @classmethod
    def fresh(cls, goal: str) -> OrchestrationCheckpoint:
        return cls(goal_digest=goal_digest(goal))

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "goal_digest": self.goal_digest,
            "phase": self.phase,
            "intents": [intent.to_dict() for intent in self.intents],
            "router_metadata": self.router_metadata,
            "specialists": {
                key: value.to_dict()
                for key, value in self.specialists.items()
            },
            "composed": self.composed.to_dict() if self.composed else None,
        }

    @classmethod
    def from_dict(cls, value: dict[str, Any], *, goal: str) -> OrchestrationCheckpoint:
        if int(value.get("version") or 0) != CHECKPOINT_VERSION:
            raise ValueError("Unsupported orchestration checkpoint version")
        expected_digest = goal_digest(goal)
        if str(value.get("goal_digest") or "") != expected_digest:
            raise ValueError("Orchestration checkpoint does not belong to this goal")
        phase = str(value.get("phase") or "new")
        if phase not in {"new", "routed", "specialists", "composed"}:
            phase = "new"
        intents = [
            IntentDecision.from_dict(item)
            for item in (value.get("intents") or [])
            if isinstance(item, dict)
        ]
        specialists: dict[IntentKey, SpecialistCheckpoint] = {}
        raw_specialists = value.get("specialists")
        if isinstance(raw_specialists, dict):
            for raw_key, raw_step in raw_specialists.items():
                if not isinstance(raw_step, dict):
                    continue
                try:
                    key = _intent_key(raw_key)
                except ValueError:
                    continue
                specialists[key] = SpecialistCheckpoint.from_dict(raw_step)
        raw_composed = value.get("composed")
        return cls(
            goal_digest=expected_digest,
            phase=cast(Any, phase),
            intents=intents,
            router_metadata=(
                dict(value["router_metadata"])
                if isinstance(value.get("router_metadata"), dict)
                else {}
            ),
            specialists=specialists,
            composed=ComposedDraft.from_dict(raw_composed) if isinstance(raw_composed, dict) else None,
        )

    def json_size(self) -> int:
        return len(json.dumps(self.to_dict(), sort_keys=True, default=str))


@dataclass(frozen=True)
class OrchestrationResult:
    intents: tuple[IntentDecision, ...]
    drafts: tuple[SpecialistDraft, ...]
    composed: ComposedDraft | None
    checkpoint: dict[str, Any]
    metadata: dict[str, Any]
