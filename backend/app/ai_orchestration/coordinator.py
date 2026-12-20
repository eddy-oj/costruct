from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Sequence
import re
from typing import Any, Protocol

from .composer import DraftComposer
from .context_broker import ContextBroker
from .router import IntentRouter
from .types import (
    ContextPack,
    IntentDecision,
    IntentKey,
    OrchestrationCheckpoint,
    OrchestrationResult,
    SpecialistCheckpoint,
    SpecialistDraft,
    SpecialistRequest,
)


MAX_SPECIALISTS = 4
MAX_CONCURRENT_SPECIALISTS = 3
MAX_REPAIRS_PER_SPECIALIST = 1

CheckpointCallback = Callable[[dict[str, Any]], Awaitable[None]]
DraftValidator = Callable[[IntentDecision, SpecialistDraft, ContextPack], Sequence[str]]


class SpecialistGenerator(Protocol):
    async def __call__(self, request: SpecialistRequest) -> SpecialistDraft: ...


_SENSITIVE_ERROR_PATTERNS = (
    re.compile(r"(?i)\bBearer\s+[^\s,;]+"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{8,}\b"),
    re.compile(r"(?i)(?:api[_ -]?key|x-api-key)\s*[:=]\s*[^\s,;]+"),
)


def _safe_specialist_error(error: BaseException) -> tuple[str, str]:
    """Return a useful bounded cause without leaking provider credentials."""
    error_type = type(error).__name__[:160]
    message = " ".join(str(error).split())
    for pattern in _SENSITIVE_ERROR_PATTERNS:
        message = pattern.sub("[redacted credential]", message)
    return error_type, (message[:600] or "The specialist provider call failed without a diagnostic.")


class OrchestrationExecutionError(RuntimeError):
    """A transient specialist failure left a resumable, diagnosable checkpoint."""

    def __init__(self, intent: IntentKey, cause: BaseException) -> None:
        error_type, error_message = _safe_specialist_error(cause)
        super().__init__(
            f"The {intent.replace('_', ' ')} specialist failed "
            f"({error_type}): {error_message}"
        )
        self.intent = intent
        self.error_type = error_type
        self.error_message = error_message


class RecoverableSpecialistGenerationError(RuntimeError):
    """A billed provider result that should consume the one validation repair."""

    def __init__(
        self,
        validation_error: str,
        *,
        usage_reports: Sequence[dict[str, Any]] = (),
    ) -> None:
        super().__init__(validation_error)
        self.validation_error = str(validation_error)[:1000]
        self.usage_reports = tuple(dict(item) for item in usage_reports)


class SpecialistOrchestrator:
    """Bounded route/fan-out/compose workflow with serializable step state."""

    def __init__(
        self,
        *,
        router: IntentRouter,
        generate: SpecialistGenerator,
        validate: DraftValidator,
        composer: DraftComposer | None = None,
        checkpoint_callback: CheckpointCallback | None = None,
        max_specialists: int = MAX_SPECIALISTS,
        max_concurrency: int = MAX_CONCURRENT_SPECIALISTS,
        max_repairs: int = MAX_REPAIRS_PER_SPECIALIST,
    ) -> None:
        self.router = router
        self.generate = generate
        self.validate = validate
        self.composer = composer or DraftComposer()
        self.checkpoint_callback = checkpoint_callback
        self.max_specialists = min(MAX_SPECIALISTS, max(1, max_specialists))
        self.max_concurrency = min(MAX_CONCURRENT_SPECIALISTS, max(1, max_concurrency))
        self.max_repairs = min(MAX_REPAIRS_PER_SPECIALIST, max(0, max_repairs))
        self._checkpoint_lock = asyncio.Lock()

    async def run(
        self,
        *,
        goal: str,
        project_context: dict[str, Any],
        active_board_id: str | None = None,
        checkpoint: dict[str, Any] | None = None,
    ) -> OrchestrationResult:
        state = (
            OrchestrationCheckpoint.from_dict(checkpoint, goal=goal)
            if checkpoint
            else OrchestrationCheckpoint.fresh(goal)
        )
        if state.phase == "composed":
            return self._result(state)

        if not state.intents:
            intents, router_metadata = await self.router.route(goal)
            state.intents = list(intents[: self.max_specialists])
            state.router_metadata = dict(router_metadata)
            state.specialists = {
                intent.key: SpecialistCheckpoint()
                for intent in state.intents
            }
            state.phase = "routed"
            await self._persist(state)
        else:
            state.intents = state.intents[: self.max_specialists]
            for intent in state.intents:
                state.specialists.setdefault(intent.key, SpecialistCheckpoint())

        broker = ContextBroker(project_context, active_board_id=active_board_id)
        semaphore = asyncio.Semaphore(self.max_concurrency)
        context_metadata: dict[str, Any] = {}

        async def run_specialist(decision: IntentDecision) -> None:
            step = state.specialists[decision.key]
            context = broker.build(decision.key)
            context_metadata[decision.key] = context.metadata
            if step.status in {"completed", "invalid"}:
                return
            async with semaphore:
                await self._execute_specialist(
                    state=state,
                    goal=goal,
                    decision=decision,
                    context=context,
                )

        results = await asyncio.gather(
            *(run_specialist(decision) for decision in state.intents),
            return_exceptions=True,
        )
        failures = [
            (decision, result)
            for decision, result in zip(state.intents, results, strict=True)
            if isinstance(result, BaseException)
        ]
        if failures:
            decision, error = failures[0]
            if isinstance(error, asyncio.CancelledError):
                raise error
            raise OrchestrationExecutionError(decision.key, error) from error

        state.phase = "specialists"
        await self._persist(state)
        has_invalid_specialist = any(
            state.specialists[decision.key].status == "invalid"
            for decision in state.intents
        )
        drafts = [
            state.specialists[decision.key].draft
            for decision in state.intents
            if state.specialists[decision.key].status == "completed"
            and state.specialists[decision.key].draft is not None
        ]
        # A partial multi-domain proposal would silently omit part of the
        # user's explicit request. Keep the valid drafts/checkpoint for
        # diagnostics, but fail closed until every selected specialist passes.
        state.composed = None if has_invalid_specialist else self.composer.compose(
            goal=goal,
            intents=state.intents,
            drafts=drafts,
            router_metadata=state.router_metadata,
            context_metadata=context_metadata,
        )
        state.phase = "composed"
        await self._persist(state)
        return self._result(state)

    async def _execute_specialist(
        self,
        *,
        state: OrchestrationCheckpoint,
        goal: str,
        decision: IntentDecision,
        context: ContextPack,
    ) -> None:
        step = state.specialists[decision.key]
        validation_errors = step.validation_errors
        while True:
            step.status = "running"
            step.attempt += 1
            step.error_type = ""
            await self._persist(state)
            request = SpecialistRequest(
                goal=goal,
                decision=decision,
                context=context,
                attempt=step.attempt,
                validation_errors=validation_errors,
            )
            try:
                draft = await self.generate(request)
            except asyncio.CancelledError:
                step.status = "pending"
                await self._persist(state)
                raise
            except RecoverableSpecialistGenerationError as error:
                step.usage_reports.extend(dict(report) for report in error.usage_reports)
                validation_errors = (error.validation_error,)
                step.validation_errors = validation_errors
                step.error_type, step.error_message = _safe_specialist_error(error)
                if step.repair_count >= self.max_repairs:
                    step.status = "invalid"
                    await self._persist(state)
                    return
                step.repair_count += 1
                step.status = "pending"
                await self._persist(state)
                continue
            except Exception as error:
                step.status = "pending"
                step.error_type, step.error_message = _safe_specialist_error(error)
                await self._persist(state)
                raise
            step.usage_reports.extend(dict(report) for report in draft.usage_reports)
            if draft.intent != decision.key:
                validation_errors = (
                    f"Specialist returned {draft.intent} output for the {decision.key} route",
                )
            else:
                validation_errors = tuple(
                    str(item)[:1000]
                    for item in self.validate(decision, draft, context)
                    if str(item).strip()
                )
            step.draft = draft
            step.validation_errors = validation_errors
            if not validation_errors:
                step.status = "completed"
                await self._persist(state)
                return
            if step.repair_count >= self.max_repairs:
                step.status = "invalid"
                await self._persist(state)
                return
            step.repair_count += 1
            await self._persist(state)

    async def _persist(self, state: OrchestrationCheckpoint) -> None:
        if self.checkpoint_callback is None:
            return
        async with self._checkpoint_lock:
            await self.checkpoint_callback(state.to_dict())

    @staticmethod
    def _result(state: OrchestrationCheckpoint) -> OrchestrationResult:
        drafts = tuple(
            step.draft
            for intent in state.intents
            if (step := state.specialists.get(intent.key)) is not None
            and step.status == "completed"
            and step.draft is not None
        )
        invalid = {
            intent.key: list(step.validation_errors)
            for intent in state.intents
            if (step := state.specialists.get(intent.key)) is not None
            and step.status == "invalid"
        }
        usage_reports = [
            report
            for intent in state.intents
            if (step := state.specialists.get(intent.key)) is not None
            for report in step.usage_reports
        ]
        return OrchestrationResult(
            intents=tuple(state.intents),
            drafts=drafts,
            composed=state.composed,
            checkpoint=state.to_dict(),
            metadata={
                "backend": "bounded_specialists_v1",
                "selected_specialists": [intent.key for intent in state.intents],
                "invalid_specialists": invalid,
                "usage_reports": usage_reports,
            },
        )
