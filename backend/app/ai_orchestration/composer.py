from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from .types import ComposedDraft, IntentDecision, SpecialistDraft


class DraftComposer:
    """Join specialist drafts in router order without another model call."""

    def compose(
        self,
        *,
        goal: str,
        intents: Sequence[IntentDecision],
        drafts: Sequence[SpecialistDraft],
        router_metadata: dict[str, Any] | None = None,
        context_metadata: dict[str, Any] | None = None,
    ) -> ComposedDraft | None:
        order = {intent.key: index for index, intent in enumerate(intents)}
        ordered = sorted(drafts, key=lambda draft: order.get(draft.intent, len(order)))
        operations = tuple(
            operation
            for draft in ordered
            for operation in draft.operations
        )
        if not operations:
            return None
        sections = tuple(
            draft.review_section or {
                "key": draft.intent,
                "title": draft.intent.replace("_", " ").title(),
                "summary": draft.summary,
                "operation_count": len(draft.operations),
            }
            for draft in ordered
        )
        summaries = [draft.summary.strip() for draft in ordered if draft.summary.strip()]
        summary = " ".join(summaries)[:1200] or f"Create a governed change for: {goal}"[:1200]
        diagnostics = {
            "router": dict(router_metadata or {}),
            "context": dict(context_metadata or {}),
            "specialists": [
                {
                    "intent": draft.intent,
                    "operation_count": len(draft.operations),
                    "diagnostics": draft.diagnostics,
                }
                for draft in ordered
            ],
        }
        return ComposedDraft(
            summary=summary,
            operations=operations,
            review_sections=sections,
            diagnostics=diagnostics,
        )
