from __future__ import annotations

import re
import secrets
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from math import ceil
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..ai_access import require_member_ai_access
from ..ai_modes import READ_ONLY_AI_MODES, canonical_ai_mode
from ..ai_orchestration.model_resolution import ResolvedOrchestrationModel, resolve_orchestration_model
from ..audit import record_project_event
from ..change_sets import (
    apply_project_change_set_in_session,
    bind_bpmn_validation_to_version,
    bind_restored_bpmn_definitions_to_version,
    create_worker_change_proposal,
    mark_change_set_failed,
    normalize_worker_change_set,
)
from ..config import settings
from ..database import get_session
from ..dependencies import get_current_user, project_role, require_project_role
from ..entitlements import (
    agent_run_usage_totals,
    provider_call_cost_reservation,
    provider_usage_cost_from_rates,
    record_agent_usage,
    release_agent_run_credits,
    require_agent_run_credit_reservation,
    reserve_agent_run_credits,
)
from ..events import next_project_sequence
from ..mcp_content import get_board_snapshot, get_project_context
from ..models import (
    AIContextUpload,
    AIConversation,
    AIMessage,
    AIGoal,
    AIGoalEvent,
    AIUsageEvent,
    AgentRun,
    AgentRunEvent,
    AgentRunStep,
    AIOrchestrationOverride,
    OperationalWorker,
    Project,
    ProjectChangeProposal,
    ProjectVersion,
    CreditReservation,
    User,
)
from ..organization_ai import OrganizationAIError, resolve_organization_ai_model
from ..project_versions import create_project_version, latest_project_version, reconstruct_version_state, restore_project_state, serialize_project_state
from ..schemas import (
    AgentPlanUndo,
    AgentProviderCallPreflight,
    AgentProviderUsageIngest,
    AgentRunCreate,
    AgentRunRetry,
    AgentWorkerComplete,
    AgentWorkerHeartbeat,
    AgentWorkerLease,
    AgentWorkerStepCheckpoint,
    OperationalWorkerHeartbeat,
)
from ..security import token_digest
from ..websocket_manager import connections

router = APIRouter(tags=["agent-runs"])

TERMINAL_STATUSES = {"completed", "rejected", "failed", "cancelled"}
LEASED_STATUSES = {"leased", "running"}
STEP_KEY_PATTERN = re.compile(r"^[A-Za-z0-9_.:-]{1,96}$")
# OpenAI's non-generative input-token endpoint and the completed Responses
# usage record can differ by a few provider-internal metering tokens even when
# the exact counted payload is dispatched. Reserve a small, explicit bound up
# front; it is included in both the credit and worst-case USD envelopes.
PROVIDER_INPUT_METERING_ALLOWANCE_TOKENS = 64
MANUAL_RETRY_CONTEXT_KEYS = {
    "active_board_id",
    "viewed_board_id",
    "target_board_id",
    "board_target",
    "attachment_ids",
    "chat_mode",
    "context",
    "selected_skill_ids",
    "conversation_mode",
    "turn_route",
    "previous_turn",
    "explicit_document_artifact",
}


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def comparable_utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


async def agent_run_creator_blocker(session: AsyncSession, run: AgentRun) -> str | None:
    """Fail closed when a run's original authority or current AI policy changed."""
    creator = await session.get(User, run.created_by_id)
    if not creator or not creator.is_active:
        return "The original agent-run creator is no longer an active user."
    role = await project_role(session, run.project_id, run.created_by_id)
    if role not in {"editor", "administrator", "owner"}:
        return "The original agent-run creator no longer has project editor access."
    try:
        await require_member_ai_access(session, run.project_id, run.created_by_id)
    except HTTPException as error:
        detail = error.detail if isinstance(error.detail, dict) else {}
        return str(detail.get("message") or error.detail)
    # Runs persist their original selection for replay, but project owners can
    # revoke AI, a mode, write access, or a model while work is queued/in
    # flight. Recheck that current policy at every lease/preflight/apply gate.
    from .ai_admin import (
        organization_policy_for_project,
        platform_config,
        project_config,
        project_config_view,
    )

    platform = await platform_config(session)
    project = await project_config(session, run.project_id)
    policy = project_config_view(
        project,
        platform,
        await organization_policy_for_project(session, run.project_id),
    )
    checkpoint = run.checkpoint if isinstance(run.checkpoint, dict) else {}
    mode = canonical_ai_mode(checkpoint.get("chat_mode"), default="agent")
    if not policy["is_enabled"]:
        return "AI is no longer enabled by the effective project policy."
    if mode not in policy["allowed_modes"]:
        return f"{mode.title()} mode is no longer enabled by the effective project policy."

    selected_model_id = str(checkpoint.get("model_selection_id") or run.model_selection_id or "").strip()
    provider = str(checkpoint.get("requested_provider") or run.provider or "").strip()
    model_name = str(checkpoint.get("requested_model_name") or run.model_name or "").strip()
    if selected_model_id or provider and model_name:
        allowed_ids = set(project.allowed_model_ids or [])
        if not allowed_ids and project.allowed_model_names:
            allowed_ids = {f"openai:{name}" for name in project.allowed_model_names}
        if allowed_ids and (selected_model_id or f"{provider}:{model_name}") not in allowed_ids:
            return "The selected AI model is no longer enabled for this project."
    return None


def add_run_event(
    session: AsyncSession,
    run: AgentRun,
    event_type: str,
    *,
    actor_id: UUID | None = None,
    message: str = "",
    data: dict[str, Any] | None = None,
) -> None:
    session.add(AgentRunEvent(
        run_id=run.id,
        project_id=run.project_id,
        actor_id=actor_id,
        event_type=event_type,
        message=message,
        data=data or {},
    ))


def run_payload(
    run: AgentRun,
    proposal_id: UUID | None,
    usage: dict[str, Any] | None = None,
) -> dict[str, Any]:
    usage = usage or {}
    return {
        "id": str(run.id),
        "project_id": str(run.project_id),
        "created_by_id": str(run.created_by_id),
        "conversation_id": str(run.conversation_id) if run.conversation_id else None,
        "goal_id": str(run.goal_id) if run.goal_id else None,
        "goal_step": run.goal_step,
        "base_version_id": str(run.base_version_id),
        "title": run.title,
        "instructions": run.instructions,
        "status": run.status,
        "provider": run.provider,
        "model_name": run.model_name,
        "model_selection_id": run.model_selection_id,
        "credential_source": run.credential_source,
        "reasoning_effort": run.reasoning_effort,
        "worker_id": run.worker_id,
        "attempt": run.attempt,
        "max_attempts": run.max_attempts,
        "credit_budget": run.credit_budget,
        "credits_consumed": usage.get("credits_consumed", 0),
        "execution_units": usage.get("execution_units", usage.get("credits_consumed", 0)),
        "credits_reserved": usage.get("credits_reserved", 0),
        "input_tokens": usage.get("input_tokens", 0),
        "output_tokens": usage.get("output_tokens", 0),
        "cached_input_tokens": usage.get("cached_input_tokens", 0),
        "cache_creation_input_tokens": usage.get("cache_creation_input_tokens", 0),
        "cache_creation_5m_input_tokens": usage.get("cache_creation_5m_input_tokens", 0),
        "cache_creation_1h_input_tokens": usage.get("cache_creation_1h_input_tokens", 0),
        "provider_request_count": usage.get("provider_request_count", 0),
        "positive_cost_record_count": usage.get("positive_cost_record_count", 0),
        "recorded_provider_cost_usd": usage.get("recorded_provider_cost_usd", Decimal("0")),
        "progress": run.progress,
        "checkpoint": run.checkpoint,
        "result": run.result,
        "error": run.error,
        "proposal_id": str(proposal_id) if proposal_id else None,
        "lease_expires_at": run.lease_expires_at.isoformat() if run.lease_expires_at else None,
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
        "created_at": run.created_at.isoformat(),
        "updated_at": run.updated_at.isoformat(),
    }


def step_payload(step: AgentRunStep) -> dict[str, Any]:
    return {
        "id": str(step.id),
        "run_id": str(step.run_id),
        "step_key": step.step_key,
        "sequence": step.sequence,
        "role": step.role,
        "domain": step.domain,
        "status": step.status,
        "attempt": step.attempt,
        "provider": step.provider,
        "model_name": step.model_name,
        "reasoning_effort": step.reasoning_effort,
        "checkpoint": step.checkpoint,
        "result": step.result,
        "validation_report": step.validation_report,
        "error": step.error,
        "started_at": step.started_at.isoformat() if step.started_at else None,
        "finished_at": step.finished_at.isoformat() if step.finished_at else None,
        "created_at": step.created_at.isoformat(),
        "updated_at": step.updated_at.isoformat(),
    }


async def run_view(session: AsyncSession, run: AgentRun, *, include_events: bool = False) -> dict[str, Any]:
    proposal_id = await session.scalar(
        select(ProjectChangeProposal.id).where(ProjectChangeProposal.agent_run_id == run.id)
    )
    usage = (await agent_run_usage_totals(session, [run.id])).get(run.id, {})
    payload = run_payload(run, proposal_id, usage)
    steps = list(await session.scalars(
        select(AgentRunStep)
        .where(AgentRunStep.run_id == run.id)
        .order_by(AgentRunStep.sequence, AgentRunStep.created_at)
    ))
    payload["orchestration_steps"] = [step_payload(step) for step in steps]
    if include_events:
        events = list(await session.scalars(
            select(AgentRunEvent).where(AgentRunEvent.run_id == run.id).order_by(AgentRunEvent.created_at)
        ))
        payload["events"] = [{
            "id": str(event.id),
            "event_type": event.event_type,
            "message": event.message,
            "data": event.data,
            "created_at": event.created_at.isoformat(),
        } for event in events]
    return payload


async def sync_run_message(session: AsyncSession, run: AgentRun) -> None:
    """Persist the rendered assistant turn so later chat turns receive real history."""
    message = await session.scalar(select(AIMessage).where(AIMessage.agent_run_id == run.id))
    if not message:
        return
    summary = run.result.get("summary") if isinstance(run.result, dict) else None
    if summary:
        message.content = str(summary).strip()[:20_000]
    elif run.status == "failed" and run.error:
        message.content = run.error.strip()[:20_000]
    message.status = {
        "completed": "complete",
        "rejected": "cancelled",
        "cancelled": "cancelled",
    }.get(run.status, run.status)


async def require_worker_secret(
    worker_secret: str | None = Header(default=None, alias="X-Costruct-Worker-Secret"),
) -> None:
    if not settings.agent_worker_secret:
        raise HTTPException(status_code=503, detail="Agent workers are not configured")
    if not worker_secret or not secrets.compare_digest(worker_secret, settings.agent_worker_secret):
        raise HTTPException(status_code=401, detail="Invalid worker credential")


def require_valid_lease(run: AgentRun, raw_token: str) -> None:
    if run.status not in LEASED_STATUSES or not run.lease_token_hash or not run.lease_expires_at:
        raise HTTPException(status_code=409, detail="Agent run has no active lease")
    if comparable_utc(run.lease_expires_at) <= utc_now():
        raise HTTPException(status_code=409, detail="Agent run lease has expired")
    if not secrets.compare_digest(run.lease_token_hash, token_digest(raw_token)):
        raise HTTPException(status_code=401, detail="Invalid lease token")


async def validate_real_ai_release_usage_report(
    session: AsyncSession,
    run: AgentRun,
    usage_report: Any,
) -> dict[str, Any] | None:
    """Bind new usage to one unconsumed, server-reserved request envelope.

    The release gate adds suite caps, but the accounting admission itself is a
    production invariant for every editor-chat provider call.
    """
    release_gate = real_ai_release_gate_applies(run)
    existing = await session.scalar(select(AIUsageEvent).where(
        AIUsageEvent.provider == usage_report.provider.strip(),
        AIUsageEvent.provider_request_id == usage_report.provider_request_id.strip(),
    ))
    if existing is not None:
        if existing.agent_run_id == run.id:
            return None
        raise HTTPException(status_code=409, detail={
            "code": (
                "real_ai_release_provider_identity_reused"
                if release_gate else "provider_request_identity_reused"
            ),
            "message": "The provider request identity is already bound to a different run.",
        })

    checkpoint = dict(run.checkpoint or {})
    admissions = [
        dict(item) for item in checkpoint.get("provider_call_admissions", [])
        if isinstance(item, dict)
    ]
    admission = next((
        item for item in admissions
        if not item.get("usage_recorded")
        and item.get("step_key") == usage_report.step_key
        and item.get("provider") == usage_report.provider.strip()
        and item.get("model_name") == usage_report.model_name.strip()
    ), None)
    if admission is None:
        # Backwards-compatible ingestion for non-chat/legacy workers that did
        # not start a server-side provider-call admission. Editor chat always
        # increments provider_calls_started before dispatch.
        if not admissions and int(checkpoint.get("provider_calls_started") or 0) == 0:
            return None
        raise HTTPException(status_code=409, detail={
            "code": (
                "real_ai_release_usage_not_admitted"
                if release_gate else "provider_usage_not_admitted"
            ),
            "message": "Provider usage does not match an unconsumed bounded admission.",
        })
    input_limit = int(admission.get("input_token_limit") or 0)
    output_limit = int(admission.get("output_token_limit") or 0)
    token_envelope = int(admission.get("token_envelope") or 0)
    if token_envelope > 0 and (
        input_limit > 0 and usage_report.input_tokens > input_limit
        or output_limit > 0 and usage_report.output_tokens > output_limit
        or usage_report.input_tokens + usage_report.output_tokens > token_envelope
    ):
        raise HTTPException(status_code=409, detail={
            "code": (
                "real_ai_release_usage_exceeds_admission"
                if release_gate else "provider_usage_exceeds_admission"
            ),
            "message": "Provider usage exceeded its counted input or bounded output reservation.",
            "input_token_limit": input_limit,
            "output_token_limit": output_limit,
            "token_envelope": token_envelope,
        })
    expected_source = str(admission.get("credential_source") or run.credential_source)
    if expected_source != run.credential_source:
        raise HTTPException(status_code=409, detail={
            "code": "provider_usage_account_mismatch",
            "message": "Provider usage does not match the admitted billing account source.",
        })
    expected_connection = str(admission.get("organization_ai_provider_connection_id") or "")
    actual_connection = str(run.organization_ai_provider_connection_id or "")
    if expected_source == "organization" and expected_connection != actual_connection:
        raise HTTPException(status_code=409, detail={
            "code": "provider_usage_account_mismatch",
            "message": "Provider usage does not match the admitted organisation provider account.",
        })
    pricing_rates = admission.get("pricing_rates")
    if expected_source == "platform" and not isinstance(pricing_rates, dict):
        raise HTTPException(status_code=409, detail={
            "code": (
                "real_ai_release_pricing_snapshot_missing"
                if release_gate else "provider_pricing_snapshot_missing"
            ),
            "message": "The bounded admission has no immutable provider pricing snapshot.",
        })
    actual_cost = (
        provider_usage_cost_from_rates(usage_report, pricing_rates)
        if expected_source == "platform" else Decimal("0")
    )
    cost_envelope = _checkpoint_decimal(
        {"cost": admission.get("cost_envelope_usd")}, "cost"
    )
    if expected_source == "platform" and actual_cost > cost_envelope:
        raise HTTPException(status_code=409, detail={
            "code": (
                "real_ai_release_usage_cost_exceeds_admission"
                if release_gate else "provider_usage_cost_exceeds_admission"
            ),
            "message": "Recorded provider cost exceeded its pre-dispatch reservation.",
            "cost_envelope_usd": str(cost_envelope),
        })
    admission["usage_recorded"] = True
    checkpoint["provider_call_admissions"] = admissions
    run.checkpoint = checkpoint
    return pricing_rates if isinstance(pricing_rates, dict) else None


async def record_worker_usage_reports(
    session: AsyncSession,
    run: AgentRun,
    reports: list[Any],
) -> int:
    credits_recorded = 0
    for usage_report in reports:
        pricing_rates = await validate_real_ai_release_usage_report(
            session, run, usage_report
        )
        step_id: UUID | None = None
        if usage_report.step_key:
            step_id = await session.scalar(select(AgentRunStep.id).where(
                AgentRunStep.run_id == run.id,
                AgentRunStep.step_key == usage_report.step_key,
            ))
            if step_id is None:
                add_run_event(
                    session,
                    run,
                    "agent_run.usage_step_missing",
                    message="Provider usage was recorded without its missing orchestration step",
                    data={"step_key": usage_report.step_key},
                )
        credits_recorded += await record_agent_usage(
            session,
            run,
            usage_report,
            agent_run_step_id=step_id,
            pricing_rates=pricing_rates,
            credential_binding=str(next((
                item.get("credential_binding")
                for item in (run.checkpoint or {}).get("provider_call_admissions", [])
                if isinstance(item, dict)
                and item.get("step_key") == usage_report.step_key
                and item.get("provider") == usage_report.provider.strip()
                and item.get("model_name") == usage_report.model_name.strip()
            ), "") or ""),
        )
    return credits_recorded


def real_ai_release_gate_applies(run: AgentRun) -> bool:
    """Return whether this call is inside the explicitly disposable release gate."""
    if not settings.real_ai_release_gate_confirm:
        return False
    if settings.real_ai_release_gate_project_id != run.project_id:
        raise HTTPException(status_code=409, detail={
            "code": "real_ai_release_gate_project_mismatch",
            "message": "The disposable release service only admits its bootstrapped project.",
        })
    if run.credential_source != "platform":
        raise HTTPException(status_code=409, detail={
            "code": "real_ai_release_gate_requires_platform_billing",
            "message": "Release acceptance requires platform-billed provider usage.",
        })
    return True


def _checkpoint_decimal(checkpoint: dict[str, Any], name: str) -> Decimal:
    try:
        value = Decimal(str(checkpoint.get(name) or "0"))
    except (InvalidOperation, ValueError) as error:
        raise HTTPException(status_code=409, detail={
            "code": "real_ai_release_gate_checkpoint_invalid",
            "message": "The persisted release-gate cost envelope is invalid.",
        }) from error
    if not value.is_finite() or value < 0:
        raise HTTPException(status_code=409, detail={
            "code": "real_ai_release_gate_checkpoint_invalid",
            "message": "The persisted release-gate cost envelope is invalid.",
        })
    return value


async def admit_real_ai_release_provider_call(
    session: AsyncSession,
    run: AgentRun,
    goal: AIGoal | None,
    resolved: ResolvedOrchestrationModel,
    payload: AgentProviderCallPreflight,
    *,
    credit_envelope: int | None = None,
    token_envelope: int | None = None,
) -> dict[str, Any] | None:
    """Reserve suite-wide call, credit and USD envelopes before dispatch."""
    if not real_ai_release_gate_applies(run):
        return None

    # Every API process contends on the disposable project row before reading
    # or incrementing aggregate envelopes. The release worker is deliberately
    # single-concurrency on SQLite; PostgreSQL callers additionally receive a
    # real row lock from this same boundary.
    locked_project = await session.scalar(
        select(Project).where(Project.id == run.project_id).with_for_update()
    )
    if locked_project is None:
        raise HTTPException(status_code=409, detail="Release-gate project is unavailable")
    suite_runs = list(await session.scalars(
        select(AgentRun).where(AgentRun.project_id == run.project_id).with_for_update()
    ))
    usage_by_run = await agent_run_usage_totals(session, [item.id for item in suite_runs])

    provider_calls_started = 0
    suite_credits_committed = 0
    goal_credits_committed = 0
    current_run_credits_committed = 0
    suite_cost_committed = Decimal("0")
    for item in suite_runs:
        item_checkpoint = dict(item.checkpoint or {})
        usage = usage_by_run.get(item.id, {})
        provider_calls_started += int(item_checkpoint.get("provider_calls_started") or 0)
        credits_committed = max(
            int(usage.get("credits_consumed") or 0),
            int(item_checkpoint.get("provider_credit_envelopes_started") or 0),
        )
        suite_credits_committed += credits_committed
        if item.id == run.id:
            current_run_credits_committed = credits_committed
        if goal is not None and item.goal_id == goal.id:
            goal_credits_committed += credits_committed
        suite_cost_committed += max(
            Decimal(usage.get("recorded_provider_cost_usd") or 0),
            _checkpoint_decimal(item_checkpoint, "provider_cost_envelopes_started_usd"),
        )

    effective_credit_envelope = credit_envelope or payload.credit_envelope
    effective_token_envelope = token_envelope or effective_credit_envelope * 1000
    call_cost_envelope, pricing_rates = await provider_call_cost_reservation(
        session,
        provider=resolved.provider,
        model_name=resolved.model_name,
        token_envelope=effective_token_envelope,
    )
    checks = (
        (
            provider_calls_started + 1 > settings.real_ai_release_max_provider_calls,
            "real_ai_release_provider_call_cap",
            "The release suite provider-call cap cannot admit another dispatch.",
        ),
        (
            goal is None
            and current_run_credits_committed + effective_credit_envelope
            > settings.real_ai_release_max_ordinary_credits,
            "real_ai_release_ordinary_credit_cap",
            "The release suite ordinary-run credit cap cannot admit another dispatch.",
        ),
        (
            suite_credits_committed + effective_credit_envelope
            > settings.real_ai_release_max_suite_credits,
            "real_ai_release_suite_credit_cap",
            "The release suite credit cap cannot admit another dispatch.",
        ),
        (
            goal is not None
            and goal_credits_committed + effective_credit_envelope
            > settings.real_ai_release_max_goal_credits,
            "real_ai_release_goal_credit_cap",
            "The release suite Goal credit cap cannot admit another dispatch.",
        ),
        (
            suite_cost_committed + call_cost_envelope
            > settings.real_ai_release_max_cost_usd,
            "real_ai_release_cost_cap",
            "The release suite USD cost cap cannot admit another dispatch.",
        ),
    )
    for blocked, code, message in checks:
        if blocked:
            raise HTTPException(status_code=409, detail={
                "code": code,
                "message": message,
                "provider_calls_started": provider_calls_started,
                "suite_credits_committed": suite_credits_committed,
                "current_run_credits_committed": current_run_credits_committed,
                "goal_credits_committed": goal_credits_committed,
                "suite_cost_committed_usd": str(suite_cost_committed),
            })
    return {
        "provider_calls_started": provider_calls_started + 1,
        "suite_credits_committed": suite_credits_committed + effective_credit_envelope,
        "current_run_credits_committed": current_run_credits_committed + effective_credit_envelope,
        "goal_credits_committed": (
            goal_credits_committed + effective_credit_envelope if goal is not None else 0
        ),
        "suite_cost_committed_usd": suite_cost_committed + call_cost_envelope,
        "call_cost_envelope_usd": call_cost_envelope,
        "call_token_envelope": effective_token_envelope,
        "call_credit_envelope": effective_credit_envelope,
        "pricing_rates": pricing_rates,
    }


async def require_real_ai_release_usage_evidence(
    session: AsyncSession,
    run: AgentRun,
    *,
    require_token_count_parity: bool = True,
) -> None:
    """Require one metered usage identity per admitted editor-chat call."""
    release_enabled = real_ai_release_gate_applies(run)
    admitted = int((run.checkpoint or {}).get("provider_calls_started") or 0)
    if admitted <= 0:
        return
    admissions = [
        item for item in (run.checkpoint or {}).get("provider_call_admissions", [])
        if isinstance(item, dict)
    ]
    token_count_control_calls = int(
        (run.checkpoint or {}).get("provider_token_count_calls_started") or 0
    )
    token_count_evidence_complete = (
        token_count_control_calls == admitted
        if release_enabled and require_token_count_parity
        else token_count_control_calls >= admitted if release_enabled else True
    )
    bounded_usage_complete = (
        len(admissions) == admitted
        and all(item.get("usage_recorded") is True for item in admissions)
        and token_count_evidence_complete
    )
    usage = (await agent_run_usage_totals(session, [run.id])).get(run.id, {})
    provider_requests = int(usage.get("provider_request_count") or 0)
    positive_cost_records = int(usage.get("positive_cost_record_count") or 0)
    actual_cost = Decimal(usage.get("recorded_provider_cost_usd") or 0)
    platform_billed = run.credential_source == "platform"
    if (
        provider_requests != admitted
        or (platform_billed and positive_cost_records != admitted)
        or (platform_billed and actual_cost <= 0)
        or not bounded_usage_complete
    ):
        raise HTTPException(status_code=409, detail={
            "code": (
                "real_ai_release_usage_evidence_incomplete"
                if release_enabled else "provider_usage_evidence_incomplete"
            ),
            "message": "Every admitted provider call requires one usage identity and every platform-billed call requires one positive cost record.",
            "provider_calls_started": admitted,
            "provider_request_count": provider_requests,
            "positive_cost_record_count": positive_cost_records,
            "recorded_provider_cost_usd": str(actual_cost),
            "bounded_admission_count": len(admissions),
            "bounded_usage_complete": bounded_usage_complete,
            "provider_token_count_control_calls": token_count_control_calls,
        })


async def quarantine_unreconciled_provider_call(
    session: AsyncSession,
    run: AgentRun,
    detail: dict[str, Any],
) -> None:
    """Keep customer funds held when a dispatched call has no usage evidence."""
    checkpoint = dict(run.checkpoint or {})
    checkpoint["billing_reconciliation_required"] = {
        **detail,
        "detected_at": utc_now().isoformat(),
    }
    run.checkpoint = checkpoint
    reservation = await session.scalar(select(CreditReservation).where(
        CreditReservation.reference_id == str(run.id),
    ).with_for_update())
    if reservation is not None and reservation.status == "reserved":
        # Unknown provider usage must never turn into an automatic free-token
        # release. An administrator reconciles and releases or settles this
        # bounded hold after checking the provider account.
        reservation.expires_at = utc_now() + timedelta(days=365)
        reservation.metadata_values = {
            **(reservation.metadata_values or {}),
            "billing_reconciliation_required": True,
            "billing_reconciliation_run_id": str(run.id),
        }


@router.post("/agent-worker/status", dependencies=[Depends(require_worker_secret)])
async def report_worker_status(
    payload: OperationalWorkerHeartbeat,
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    now = utc_now()
    worker = await session.get(OperationalWorker, payload.worker_id)
    if worker is None:
        worker = OperationalWorker(
            worker_id=payload.worker_id,
            kind=payload.kind,
            started_at=payload.started_at,
            last_seen_at=now,
        )
        session.add(worker)
    worker.kind = payload.kind
    worker.status = payload.status
    worker.capacity = payload.capacity
    worker.active_jobs = payload.active_jobs
    worker.provider = payload.provider.strip()
    worker.model_name = payload.model_name.strip()
    worker.version = payload.version.strip()
    worker.details = payload.details
    worker.started_at = payload.started_at
    worker.last_seen_at = now
    await session.commit()
    return {
        "worker_id": worker.worker_id,
        "status": worker.status,
        "last_seen_at": worker.last_seen_at.isoformat(),
    }


@router.get("/projects/{project_id}/agent-runs")
async def list_agent_runs(
    project_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> list[dict[str, Any]]:
    await require_project_role(session, project_id, user)
    runs = list(await session.scalars(
        select(AgentRun).where(AgentRun.project_id == project_id).order_by(AgentRun.created_at.desc()).limit(100)
    ))
    proposal_rows = (await session.execute(
        select(ProjectChangeProposal.agent_run_id, ProjectChangeProposal.id).where(
            ProjectChangeProposal.agent_run_id.in_([run.id for run in runs])
        )
    )).all() if runs else []
    proposal_ids = {run_id: proposal_id for run_id, proposal_id in proposal_rows}
    usage_by_run = await agent_run_usage_totals(session, [run.id for run in runs])
    return [run_payload(run, proposal_ids.get(run.id), usage_by_run.get(run.id)) for run in runs]


@router.get("/projects/{project_id}/agent-runs/{run_id}")
async def get_agent_run(
    project_id: UUID,
    run_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    await require_project_role(session, project_id, user)
    run = await session.scalar(select(AgentRun).where(AgentRun.id == run_id, AgentRun.project_id == project_id))
    if not run:
        raise HTTPException(status_code=404, detail="Agent run not found")
    return await run_view(session, run, include_events=True)


@router.post("/projects/{project_id}/agent-runs/{run_id}/undo")
async def undo_plan_agent_run(
    project_id: UUID,
    run_id: UUID,
    payload: AgentPlanUndo,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    await require_project_role(session, project_id, user, "administrator")
    project = await session.scalar(
        select(Project)
        .where(Project.id == project_id, Project.deleted_at.is_(None))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    run = await session.scalar(select(AgentRun).where(
        AgentRun.id == run_id,
        AgentRun.project_id == project_id,
    ).with_for_update())
    if not run:
        raise HTTPException(status_code=404, detail="Agent run not found")
    result = run.result if isinstance(run.result, dict) else {}
    if result.get("undone_at"):
        raise HTTPException(status_code=409, detail={
            "code": "agent_plan_already_undone",
            "message": "These Agent changes have already been undone.",
        })
    try:
        applied_version_id = UUID(str(result.get("applied_version_id") or ""))
    except ValueError as error:
        raise HTTPException(status_code=409, detail={
            "code": "agent_plan_undo_unavailable",
            "message": "The applied Agent version is unavailable.",
        }) from error
    base_version = await session.scalar(select(ProjectVersion).where(
        ProjectVersion.id == run.base_version_id,
        ProjectVersion.project_id == project_id,
    ))
    applied_version = await session.scalar(select(ProjectVersion).where(
        ProjectVersion.id == applied_version_id,
        ProjectVersion.project_id == project_id,
    ))
    if not base_version or not applied_version:
        raise HTTPException(status_code=409, detail={
            "code": "agent_plan_undo_unavailable",
            "message": "The immutable implementation versions are unavailable.",
        })
    latest = await latest_project_version(session, project_id)
    has_intervening_changes = bool(latest and latest.id != applied_version.id)
    if has_intervening_changes and not payload.acknowledge_intervening_changes:
        raise HTTPException(status_code=409, detail={
            "code": "agent_plan_undo_requires_confirmation",
            "message": "The project changed after this Agent implementation. Confirm that those later changes may be overwritten.",
            "latest_version_id": str(latest.id) if latest else None,
            "applied_version_id": str(applied_version.id),
        })

    try:
        target_state = await reconstruct_version_state(session, base_version)
        safety = await create_project_version(
            session,
            project_id,
            user,
            f"Before undoing Agent changes: {run.title[:120]}",
            commit=False,
        )
        await restore_project_state(session, project_id, target_state)
        restored = await create_project_version(
            session,
            project_id,
            user,
            f"Undid Agent changes: {run.title[:120]}",
            commit=False,
        )
        await bind_restored_bpmn_definitions_to_version(
            session,
            project_id=project_id,
            version_id=restored.id,
        )
    except ValueError as error:
        await session.rollback()
        raise HTTPException(status_code=422, detail=str(error)) from error

    undone_at = utc_now()
    run.result = {
        **result,
        "undone_at": undone_at.isoformat(),
        "undo_version_id": str(restored.id),
        "undo_safety_version_id": str(safety.id),
    }
    add_run_event(
        session,
        run,
        "agent_run.changes_undone",
        actor_id=user.id,
        message="Agent changes restored to the immutable pre-run baseline",
        data={
            "base_version_id": str(base_version.id),
            "applied_version_id": str(applied_version.id),
            "safety_version_id": str(safety.id),
            "restored_version_id": str(restored.id),
            "intervening_changes_acknowledged": has_intervening_changes,
        },
    )
    record_project_event(
        session,
        project_id=project_id,
        actor_id=user.id,
        event_type="agent_run.undone",
        entity_type="agent_run",
        entity_id=run.id,
        source="user",
        data={
            "base_version_id": str(base_version.id),
            "applied_version_id": str(applied_version.id),
            "safety_version_id": str(safety.id),
            "restored_version_id": str(restored.id),
        },
    )
    project_sequence = await next_project_sequence(session, project_id)
    await session.commit()
    await session.refresh(run)
    await connections.broadcast(project_id, {
        "type": "project.version.restored",
        "projectId": str(project_id),
        "projectSequence": project_sequence,
        "actorId": str(user.id),
        "targetVersionId": str(base_version.id),
        "restoredVersionId": str(restored.id),
    })
    return await run_view(session, run, include_events=True)


@router.post("/projects/{project_id}/agent-runs", status_code=201)
async def create_agent_run(
    project_id: UUID,
    payload: AgentRunCreate,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    await require_project_role(session, project_id, user, "editor")
    await require_member_ai_access(session, project_id, user.id)
    title = payload.title.strip()
    instructions = payload.instructions.strip()
    base_version = await create_project_version(
        session, project_id, user, f"Agent run base: {title}", commit=False
    )
    run = AgentRun(
        project_id=project_id,
        created_by_id=user.id,
        base_version_id=base_version.id,
        title=title,
        instructions=instructions,
        max_attempts=payload.max_attempts,
        credit_budget=payload.credit_budget,
        checkpoint={"initial_credit_budget": payload.credit_budget},
    )
    session.add(run)
    await session.flush()
    await reserve_agent_run_credits(
        session, run, actor_id=user.id, reason="Agent run queued"
    )
    add_run_event(session, run, "agent_run.queued", actor_id=user.id, message="Run queued for a worker")
    record_project_event(
        session,
        project_id=project_id,
        actor_id=user.id,
        event_type="agent_run.created",
        entity_type="agent_run",
        entity_id=run.id,
        source="user",
        data={
            "base_version_id": str(base_version.id),
            "title": title,
            "credit_budget": run.credit_budget,
        },
    )
    await session.commit()
    await session.refresh(run)
    return await run_view(session, run, include_events=True)


@router.post("/projects/{project_id}/agent-runs/{run_id}/cancel")
async def cancel_agent_run(
    project_id: UUID,
    run_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    await require_project_role(session, project_id, user, "editor")
    run = await session.scalar(select(AgentRun).where(
        AgentRun.id == run_id, AgentRun.project_id == project_id
    ).with_for_update())
    if not run:
        raise HTTPException(status_code=404, detail="Agent run not found")
    if run.goal_id:
        raise HTTPException(status_code=409, detail="Pause or cancel the linked Goal instead of cancelling one Goal turn")
    if run.status in TERMINAL_STATUSES:
        raise HTTPException(status_code=409, detail="Agent run has already finished")
    run.status = "cancelled"
    run.finished_at = utc_now()
    run.lease_token_hash = None
    run.lease_expires_at = None
    await release_agent_run_credits(session, run, "Agent run cancelled")
    add_run_event(session, run, "agent_run.cancelled", actor_id=user.id, message="Run cancelled by a project editor")
    record_project_event(
        session, project_id=project_id, actor_id=user.id, event_type="agent_run.cancelled",
        entity_type="agent_run", entity_id=run.id, source="user",
    )
    await session.commit()
    await session.refresh(run)
    return await run_view(session, run, include_events=True)


@router.post("/projects/{project_id}/agent-runs/{run_id}/retry")
async def retry_agent_run(
    project_id: UUID,
    run_id: UUID,
    payload: AgentRunRetry,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    await require_project_role(session, project_id, user, "editor")
    await require_member_ai_access(session, project_id, user.id)
    run = await session.scalar(select(AgentRun).where(
        AgentRun.id == run_id, AgentRun.project_id == project_id
    ).with_for_update())
    if not run:
        raise HTTPException(status_code=404, detail="Agent run not found")
    if run.goal_id:
        raise HTTPException(status_code=409, detail="Resume the linked Goal instead of retrying one Goal turn")
    creator_blocker = await agent_run_creator_blocker(session, run)
    if creator_blocker:
        raise HTTPException(status_code=403, detail={
            "code": "agent_run_creator_access_revoked",
            "message": creator_blocker,
        })
    if run.status not in {"failed", "cancelled", "rejected"}:
        raise HTTPException(status_code=409, detail="Only failed, rejected, or cancelled runs can be retried")

    previous_checkpoint = (
        deepcopy(run.checkpoint) if isinstance(run.checkpoint, dict) else {}
    )
    successor_value = previous_checkpoint.get("manual_retry_successor_run_id")
    if successor_value:
        try:
            successor_id = UUID(str(successor_value))
        except ValueError:
            successor_id = None
        successor = await session.get(AgentRun, successor_id) if successor_id else None
        if successor is not None and successor.project_id == project_id:
            # A lost HTTP response must not create two independently billable
            # executions. Return the already-created successor idempotently;
            # a later retry must target that successor instead.
            return await run_view(session, successor, include_events=True)

    base_version = await create_project_version(
        session, project_id, user, f"Agent run retry base: {run.title}", commit=False
    )

    try:
        retry_credit_budget = int(
            previous_checkpoint.get("initial_credit_budget") or run.credit_budget
        )
    except (TypeError, ValueError):
        retry_credit_budget = run.credit_budget
    retry_credit_budget = max(1, min(250, retry_credit_budget))
    requested_provider = str(
        previous_checkpoint.get("requested_provider") or run.provider or ""
    ).strip()
    requested_model_name = str(
        previous_checkpoint.get("requested_model_name") or run.model_name or ""
    ).strip()
    requested_reasoning_effort = previous_checkpoint.get(
        "reasoning_effort", run.reasoning_effort
    )
    fresh_checkpoint = {
        key: deepcopy(previous_checkpoint[key])
        for key in MANUAL_RETRY_CONTEXT_KEYS
        if key in previous_checkpoint
    }
    if run.conversation_id:
        conversation = await session.get(AIConversation, run.conversation_id)
        if conversation is not None:
            fresh_checkpoint.setdefault("chat_mode", canonical_ai_mode(conversation.mode))
            fresh_checkpoint.setdefault("context", deepcopy(conversation.context or {}))
            fresh_checkpoint.setdefault(
                "active_board_id",
                str(conversation.active_board_id) if conversation.active_board_id else None,
            )
            fresh_checkpoint.setdefault(
                "selected_skill_ids", list(conversation.selected_skill_ids or [])
            )
    try:
        previous_generation = int(previous_checkpoint.get("retry_generation") or 0)
    except (TypeError, ValueError):
        previous_generation = 0
    generation = max(0, previous_generation) + 1
    retry_root_run_id = str(
        previous_checkpoint.get("retry_root_run_id") or run.id
    )
    fresh_checkpoint.update({
        "requested_provider": requested_provider,
        "requested_model_name": requested_model_name,
        "reasoning_effort": requested_reasoning_effort,
        "initial_credit_budget": retry_credit_budget,
        "retry_generation": generation,
        "retry_parent_run_id": str(run.id),
        "retry_root_run_id": retry_root_run_id,
    })
    retry_selection_id = str(previous_checkpoint.get("model_selection_id") or run.model_selection_id or "")
    retry_credential_source = str(previous_checkpoint.get("credential_source") or run.credential_source or "platform")
    if retry_selection_id or retry_credential_source == "organization":
        fresh_checkpoint["model_selection_id"] = retry_selection_id
        fresh_checkpoint["credential_source"] = retry_credential_source
    retried_run = AgentRun(
        project_id=run.project_id,
        created_by_id=run.created_by_id,
        conversation_id=run.conversation_id,
        base_version_id=base_version.id,
        title=run.title,
        instructions=run.instructions,
        provider=requested_provider,
        model_name=requested_model_name,
        model_selection_id=str(previous_checkpoint.get("model_selection_id") or run.model_selection_id or ""),
        credential_source=run.credential_source,
        organization_ai_provider_connection_id=run.organization_ai_provider_connection_id,
        reasoning_effort=requested_reasoning_effort,
        max_attempts=run.max_attempts,
        credit_budget=retry_credit_budget,
        checkpoint=fresh_checkpoint,
    )
    session.add(retried_run)
    await session.flush()

    # Preserve the failed generation exactly as an audit record, including its
    # proposal and immutable AgentRunStep rows. Only append the successor link.
    run.checkpoint = {
        **previous_checkpoint,
        "manual_retry_successor_run_id": str(retried_run.id),
    }
    if run.conversation_id:
        session.add(AIMessage(
            conversation_id=run.conversation_id,
            project_id=run.project_id,
            created_by_id=None,
            agent_run_id=retried_run.id,
            role="assistant",
            content="",
            status="queued",
            attachment_ids=[],
        ))
    await reserve_agent_run_credits(
        session, retried_run, actor_id=user.id, reason="Agent run manually retried"
    )
    add_run_event(
        session,
        run,
        "agent_run.retry_created",
        actor_id=user.id,
        message=payload.reason.strip(),
        data={
            "successor_run_id": str(retried_run.id),
            "base_version_id": str(base_version.id),
            "retry_generation": generation,
        },
    )
    add_run_event(
        session,
        retried_run,
        "agent_run.retried",
        actor_id=user.id,
        message=payload.reason.strip(),
        data={
            "parent_run_id": str(run.id),
            "root_run_id": retry_root_run_id,
            "base_version_id": str(base_version.id),
            "retry_generation": generation,
        },
    )
    record_project_event(
        session,
        project_id=project_id,
        actor_id=user.id,
        event_type="agent_run.retried",
        entity_type="agent_run",
        entity_id=retried_run.id,
        source="user",
        data={
            "parent_run_id": str(run.id),
            "root_run_id": retry_root_run_id,
            "base_version_id": str(base_version.id),
            "retry_generation": generation,
        },
    )
    await session.commit()
    await session.refresh(retried_run)
    return await run_view(session, retried_run, include_events=True)


@router.post("/agent-worker/lease", dependencies=[Depends(require_worker_secret)], response_model=None)
async def lease_agent_run(
    payload: AgentWorkerLease,
    session: AsyncSession = Depends(get_session),
) -> Response | dict[str, Any]:
    now = utc_now()
    from .ai_goals import recover_stale_goal_applications

    if await recover_stale_goal_applications(session, now=now):
        await session.commit()
    expired = list(await session.scalars(
        select(AgentRun)
        .where(
            AgentRun.status.in_(LEASED_STATUSES),
            AgentRun.lease_expires_at.is_not(None),
            AgentRun.lease_expires_at <= now,
        )
        .with_for_update(skip_locked=True)
    ))
    for run in expired:
        run.lease_token_hash = None
        run.lease_expires_at = None
        run.worker_id = ""
        if run.attempt >= run.max_attempts:
            run.status = "failed"
            run.finished_at = now
            run.error = run.error or "Worker lease expired after the final attempt"
            await release_agent_run_credits(session, run, "Final worker lease expired")
            add_run_event(session, run, "agent_run.failed", message=run.error)
            if run.goal_id:
                from .ai_goals import fail_goal_after_terminal_run

                await fail_goal_after_terminal_run(session, run, reason=run.error)
        else:
            run.status = "queued"
            add_run_event(session, run, "agent_run.requeued", message="Worker lease expired; run returned to the queue")
    if expired:
        await session.commit()

    while True:
        run = await session.scalar(
            select(AgentRun)
            .where(AgentRun.status == "queued", AgentRun.attempt < AgentRun.max_attempts)
            .order_by(AgentRun.created_at)
            .with_for_update(skip_locked=True)
            .limit(1)
        )
        if not run:
            return Response(status_code=status.HTTP_204_NO_CONTENT)
        if not run.goal_id:
            creator_blocker = await agent_run_creator_blocker(session, run)
            if creator_blocker:
                run.status = "failed"
                run.finished_at = now
                run.error = creator_blocker
                await release_agent_run_credits(session, run, "Original agent-run creator access revoked")
                add_run_event(
                    session,
                    run,
                    "agent_run.failed",
                    message=creator_blocker,
                    data={"reason": "creator_access_revoked"},
                )
                await session.commit()
                continue
        if run.credential_source == "organization":
            try:
                # Re-check paid-plan entitlement on every lease/retry. BYOK
                # runs deliberately have no monetary reservation to inspect.
                await reserve_agent_run_credits(
                    session, run, actor_id=run.created_by_id, reason="Organisation-key run lease"
                )
            except HTTPException as error:
                run.status = "failed"
                run.finished_at = now
                run.error = "A paid plan is required before this organisation-key run can be leased"
                add_run_event(session, run, "agent_run.failed", message=run.error, data={"detail": error.detail})
                await session.commit()
                continue
            if run.goal_id:
                from .ai_goals import prepare_goal_run_for_lease

                if not await prepare_goal_run_for_lease(session, run):
                    await session.commit()
                    continue
            break
        usage = (await agent_run_usage_totals(session, [run.id])).get(run.id)
        if usage is None:
            try:
                await reserve_agent_run_credits(
                    session, run, actor_id=run.created_by_id, reason="Legacy queued run reservation"
                )
                break
            except HTTPException:
                run.status = "failed"
                run.finished_at = now
                run.error = "AI credit limit reached before the run could be leased"
                add_run_event(session, run, "agent_run.failed", message=run.error)
                await session.commit()
                continue
        if usage.get("credits_reserved", 0) <= 0:
            run.status = "failed"
            run.finished_at = now
            run.error = "The agent run exhausted its credit budget"
            add_run_event(session, run, "agent_run.failed", message=run.error)
            await session.commit()
            continue
        if run.goal_id:
            from .ai_goals import prepare_goal_run_for_lease

            if not await prepare_goal_run_for_lease(session, run):
                await session.commit()
                continue
        break

    raw_lease_token = secrets.token_urlsafe(48)
    run.status = "leased"
    run.attempt += 1
    run.worker_id = payload.worker_id.strip()
    run.lease_token_hash = token_digest(raw_lease_token)
    run.lease_expires_at = now + timedelta(seconds=payload.lease_seconds)
    run.started_at = run.started_at or now
    add_run_event(
        session, run, "agent_run.leased", message=f"Leased to {run.worker_id}",
        data={"attempt": run.attempt, "lease_seconds": payload.lease_seconds},
    )
    await session.commit()
    await session.refresh(run)
    checkpoint = run.checkpoint if isinstance(run.checkpoint, dict) else {}
    context = await get_project_context(run.project_id)
    if checkpoint.get("folder_surface") == "items":
        from ..mcp_folders import item_folder_state

        folder_state = await item_folder_state(session, run.project_id, run.created_by_id)
        assignments = list(folder_state.get("assignments") or [])
        context["modelObjectFolders"] = list(folder_state.get("folders") or [])
        context["modelObjects"] = assignments[:500]
        context["itemFolderAssignmentCount"] = len(assignments)
        context["itemFolderLimitExceeded"] = len(assignments) > 500
    from .table_contracts import read_audit as read_shared_structure_audit
    creator = await session.get(User, run.created_by_id)
    if creator is not None:
        context["sharedTableAudit"] = await read_shared_structure_audit(run.project_id, session, creator)
    active_board_id = checkpoint.get("active_board_id")
    if not active_board_id and context.get("boards"):
        active_board_id = context["boards"][0].get("id")
    if active_board_id:
        try:
            context["activeBoardSnapshot"] = await get_board_snapshot(
                run.project_id, str(active_board_id)
            )
        except (HTTPException, TypeError, ValueError):
            context["activeBoardSnapshot"] = None
    overrides = list(await session.scalars(
        select(AIOrchestrationOverride)
        .where(AIOrchestrationOverride.is_enabled.is_(True))
        .order_by(AIOrchestrationOverride.role_key)
    ))
    attachment_ids = (run.checkpoint or {}).get("attachment_ids", [])
    attachment_uuids: list[UUID] = []
    for value in attachment_ids if isinstance(attachment_ids, list) else []:
        try:
            attachment_uuids.append(UUID(str(value)))
        except ValueError:
            continue
    vision_uploads = list(await session.scalars(select(AIContextUpload).where(
        AIContextUpload.id.in_(attachment_uuids),
        AIContextUpload.project_id == run.project_id,
        AIContextUpload.expires_at > utc_now(),
        AIContextUpload.vision_image_base64 != "",
    ))) if attachment_uuids else []
    return {
        "run": await run_view(session, run),
        "lease_token": raw_lease_token,
        "project_context": context,
        "vision_attachments": [{
            "source_id": f"upload:{upload.id}", "filename": upload.filename,
            "media_type": upload.vision_media_type, "base64": upload.vision_image_base64,
        } for upload in vision_uploads],
        "credit_budget": run.credit_budget,
        "orchestration_overrides": [{
            "role_key": item.role_key,
            "provider": item.provider,
            "model_name": item.model_name,
            "reasoning_effort": item.reasoning_effort,
        } for item in overrides],
    }


@router.post("/agent-worker/runs/{run_id}/heartbeat", dependencies=[Depends(require_worker_secret)])
async def heartbeat_agent_run(
    run_id: UUID,
    payload: AgentWorkerHeartbeat,
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    run = await session.scalar(
        select(AgentRun).where(AgentRun.id == run_id).with_for_update()
    )
    if not run:
        raise HTTPException(status_code=404, detail="Agent run not found")
    require_valid_lease(run, payload.lease_token)
    run.status = "running"
    run.progress = payload.progress
    server_checkpoint = {
        key: value for key, value in (run.checkpoint or {}).items()
        if key in {
            "chat_mode", "context", "requested_model_name", "requested_provider",
            "reasoning_effort", "attachment_ids", "goal_id", "goal_step",
            "initial_credit_budget", "active_board_id", "viewed_board_id", "target_board_id", "board_target", "selected_skill_ids",
            "conversation_mode", "turn_route", "previous_turn", "explicit_document_artifact",
            "provider_credit_envelopes_started", "provider_calls_started",
            "provider_cost_envelopes_started_usd",
            "provider_token_count_calls_started",
            "provider_call_preparations", "provider_call_admissions",
            "retry_generation", "retry_parent_run_id", "retry_root_run_id",
        }
    }
    run.checkpoint = {**payload.checkpoint, **server_checkpoint}
    run.provider = payload.provider.strip()
    run.model_name = payload.model_name.strip()
    run.lease_expires_at = utc_now() + timedelta(seconds=payload.lease_seconds)
    add_run_event(
        session, run, "agent_run.progress", message=payload.message.strip(),
        data={"progress": run.progress, "checkpoint": run.checkpoint},
    )
    await session.commit()
    await session.refresh(run)
    return await run_view(session, run)


@router.post(
    "/agent-worker/runs/{run_id}/steps/{step_key}",
    dependencies=[Depends(require_worker_secret)],
)
async def checkpoint_agent_run_step(
    run_id: UUID,
    step_key: str,
    payload: AgentWorkerStepCheckpoint,
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    """Persist one orchestration node independently from the worker lease lifecycle."""
    if not STEP_KEY_PATTERN.fullmatch(step_key):
        raise HTTPException(status_code=422, detail="Invalid orchestration step key")
    run = await session.scalar(
        select(AgentRun).where(AgentRun.id == run_id).with_for_update()
    )
    if not run:
        raise HTTPException(status_code=404, detail="Agent run not found")
    require_valid_lease(run, payload.lease_token)
    step = await session.scalar(select(AgentRunStep).where(
        AgentRunStep.run_id == run.id,
        AgentRunStep.step_key == step_key,
    ).with_for_update())
    if step and (step.role != payload.role or step.domain != payload.domain):
        raise HTTPException(status_code=409, detail="Orchestration step identity cannot be changed")
    if step and step.status == "completed":
        if payload.status == "completed" and step.result == payload.result:
            return step_payload(step)
        raise HTTPException(status_code=409, detail="A completed orchestration step is immutable")
    now = utc_now()
    if not step:
        step = AgentRunStep(
            run_id=run.id,
            project_id=run.project_id,
            step_key=step_key,
            sequence=payload.sequence,
            role=payload.role,
            domain=payload.domain,
        )
        session.add(step)
    step.sequence = payload.sequence
    step.status = payload.status
    step.attempt = payload.attempt
    step.provider = payload.provider.strip()
    step.model_name = payload.model_name.strip()
    step.reasoning_effort = payload.reasoning_effort
    step.checkpoint = payload.checkpoint
    step.result = payload.result
    step.validation_report = payload.validation_report
    step.error = payload.error.strip()
    if payload.status == "running":
        step.started_at = step.started_at or now
        step.finished_at = None
    elif payload.status in {"completed", "failed", "cancelled"}:
        step.started_at = step.started_at or now
        step.finished_at = now
    run.status = "running"
    minimum_expiry = now + timedelta(seconds=60)
    run.lease_expires_at = max(
        comparable_utc(run.lease_expires_at) if run.lease_expires_at else minimum_expiry,
        minimum_expiry,
    )
    await session.commit()
    await session.refresh(step)
    return step_payload(step)


@router.post(
    "/agent-worker/runs/{run_id}/provider-call-preflight",
    dependencies=[Depends(require_worker_secret)],
)
async def preflight_agent_provider_call(
    run_id: UUID,
    payload: AgentProviderCallPreflight,
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    """Atomically admit one bounded billable orchestration call."""
    run = await session.scalar(
        select(AgentRun).where(AgentRun.id == run_id).with_for_update()
    )
    if not run:
        raise HTTPException(status_code=404, detail="Agent run not found")
    require_valid_lease(run, payload.lease_token)
    goal: AIGoal | None = None
    if run.goal_id:
        from .ai_goals import _goal_blocker

        goal = await session.scalar(select(AIGoal).where(
            AIGoal.id == run.goal_id,
        ).with_for_update())
        if not goal or goal.status != "active" or goal.last_run_id != run.id:
            raise HTTPException(status_code=409, detail="The Goal turn is no longer active")
        blocker = await _goal_blocker(session, goal)
        if blocker:
            raise HTTPException(status_code=409, detail=blocker)
    else:
        blocker = await agent_run_creator_blocker(session, run)
        if blocker:
            raise HTTPException(status_code=409, detail=blocker)

    checkpoint = dict(run.checkpoint or {})
    initial_budget = int(checkpoint.get("initial_credit_budget") or run.credit_budget)
    organization_connection_id: UUID | None = None
    if run.credential_source == "organization":
        selection_value = str(checkpoint.get("model_selection_id") or run.model_selection_id or "")
        try:
            organization_model = await resolve_organization_ai_model(
                session,
                project_id=run.project_id,
                selection_id=selection_value,
                reasoning_effort=checkpoint.get("reasoning_effort", run.reasoning_effort),
            )
        except OrganizationAIError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        resolved = ResolvedOrchestrationModel(
            role_key=payload.role,
            provider=organization_model.provider,
            model_name=organization_model.model_name,
            reasoning_effort=organization_model.reasoning_effort,
            source="run",
            credential_binding=organization_model.credential_binding,
        )
        organization_connection_id = organization_model.connection_id
        if run.organization_ai_provider_connection_id != organization_connection_id:
            raise HTTPException(status_code=409, detail={
                "code": "provider_account_binding_mismatch",
                "message": "The run no longer matches the selected organisation provider account.",
            })
    else:
        await require_agent_run_credit_reservation(session, run)
        resolved = await resolve_orchestration_model(
            session,
            role_key=payload.role,
            run_provider=str(checkpoint.get("requested_provider") or run.provider),
            run_model_name=str(checkpoint.get("requested_model_name") or run.model_name),
            run_reasoning_effort=checkpoint.get("reasoning_effort", run.reasoning_effort),
        )

    release_enabled = real_ai_release_gate_applies(run)
    exact_metering_required = resolved.provider in {"openai", "anthropic"}
    if exact_metering_required and payload.stage == "resolve":
        preparation_token = ""
        suite_token_count_calls = int(
            checkpoint.get("provider_token_count_calls_started") or 0
        )
        if release_enabled:
            locked_project = await session.scalar(
                select(Project).where(Project.id == run.project_id).with_for_update()
            )
            if locked_project is None:
                raise HTTPException(status_code=409, detail="Release-gate project is unavailable")
            suite_token_count_calls = sum(
                int((item.checkpoint or {}).get("provider_token_count_calls_started") or 0)
                for item in await session.scalars(
                    select(AgentRun).where(AgentRun.project_id == run.project_id).with_for_update()
                )
            )
        if payload.will_count_input:
            if release_enabled and (
                suite_token_count_calls + 1
                > settings.real_ai_release_max_provider_token_count_calls
            ):
                raise HTTPException(status_code=409, detail={
                    "code": "real_ai_release_token_count_call_cap",
                    "message": "The release suite cannot start another provider token-count control call.",
                    "provider_token_count_calls_started": suite_token_count_calls,
                })
            preparation_token = secrets.token_urlsafe(32)
            preparations = [
                item for item in checkpoint.get("provider_call_preparations", [])
                if isinstance(item, dict) and item.get("step_key") != payload.step_key
            ][-19:]
            preparations.append({
                # Bind the one-use preparation to this exact active lease
                # without persisting either raw token or the lease-token hash.
                "token_digest": token_digest(
                    f"{run.id}:{payload.lease_token}:{preparation_token}"
                ),
                "run_attempt": run.attempt,
                "role": payload.role,
                "step_key": payload.step_key,
                "provider": resolved.provider,
                "model_name": resolved.model_name,
                "credential_source": run.credential_source,
                "credential_binding": resolved.credential_binding,
                "organization_ai_provider_connection_id": (
                    str(organization_connection_id) if organization_connection_id else None
                ),
            })
            checkpoint["provider_call_preparations"] = preparations
            checkpoint["provider_token_count_calls_started"] = int(
                checkpoint.get("provider_token_count_calls_started") or 0
            ) + 1
            suite_token_count_calls += 1
        run.checkpoint = checkpoint
        if payload.will_count_input:
            add_run_event(
                session,
                run,
                "agent_run.provider_call_prepared",
                message=f"Prepared {payload.role} provider call for bounded admission",
                data={
                    "step_key": payload.step_key,
                    "role": payload.role,
                    "provider": resolved.provider,
                    "model_name": resolved.model_name,
                    "run_attempt": run.attempt,
                    "provider_token_count_calls_started": suite_token_count_calls,
                },
            )
        await session.commit()
        return {
            **resolved.to_dict(),
            "model_selection_id": run.model_selection_id,
            "credential_source": run.credential_source,
            "step_key": payload.step_key,
            "credit_envelope": payload.credit_envelope,
            "provider_calls_started": int(checkpoint.get("provider_calls_started") or 0),
            "credit_envelopes_started": int(
                checkpoint.get("provider_credit_envelopes_started") or 0
            ),
            "initial_credit_budget": initial_budget,
            "requires_token_envelope": True,
            "admission_complete": False,
            "preparation_token": preparation_token,
            "provider_token_count_calls_started": suite_token_count_calls,
            "release_gate": None,
            "credential_binding": resolved.credential_binding,
            "organization_ai_provider_connection_id": (
                str(organization_connection_id) if organization_connection_id else None
            ),
        }

    effective_credit_envelope = payload.credit_envelope
    token_envelope = payload.credit_envelope * 1000
    matched_preparation: dict[str, Any] | None = None
    if exact_metering_required:
        if (
            not payload.preparation_token
            or not payload.expected_provider
            or not payload.expected_model_name
            or payload.input_tokens is None
            or payload.max_output_tokens is None
        ):
            raise HTTPException(status_code=409, detail={
                "code": (
                    "real_ai_release_token_envelope_required"
                    if release_enabled else "provider_token_envelope_required"
                ),
                "message": "Provider dispatch requires a prepared, authoritatively counted request.",
            })
        preparation_digest = token_digest(
            f"{run.id}:{payload.lease_token}:{payload.preparation_token}"
        )
        matched_preparation = next((
            item for item in checkpoint.get("provider_call_preparations", [])
            if isinstance(item, dict)
            and secrets.compare_digest(str(item.get("token_digest") or ""), preparation_digest)
        ), None)
        expected_binding = {
            "run_attempt": run.attempt,
            "role": payload.role,
            "step_key": payload.step_key,
            "provider": resolved.provider,
            "model_name": resolved.model_name,
            "credential_source": run.credential_source,
            "credential_binding": resolved.credential_binding,
            "organization_ai_provider_connection_id": (
                str(organization_connection_id) if organization_connection_id else None
            ),
        }
        if matched_preparation is None or any(
            matched_preparation.get(key) != value for key, value in expected_binding.items()
        ):
            raise HTTPException(status_code=409, detail={
                "code": (
                    "real_ai_release_preparation_stale"
                    if release_enabled else "provider_preparation_stale"
                ),
                "message": "The provider-call preparation is missing, stale, or already consumed.",
            })
        if (
            payload.expected_provider != resolved.provider
            or payload.expected_model_name != resolved.model_name
        ):
            raise HTTPException(status_code=409, detail={
                "code": (
                    "real_ai_release_model_selection_changed"
                    if release_enabled else "provider_model_selection_changed"
                ),
                "message": "Provider selection changed after request preparation.",
            })
        input_token_limit = (
            payload.input_tokens + PROVIDER_INPUT_METERING_ALLOWANCE_TOKENS
        )
        token_envelope = input_token_limit + payload.max_output_tokens
        effective_credit_envelope = ceil(token_envelope / 1000)

    usage = (await agent_run_usage_totals(session, [run.id])).get(run.id, {})
    consumed = int(usage.get(
        "execution_units" if run.credential_source == "organization" else "credits_consumed",
        0,
    ))
    admitted = int(checkpoint.get("provider_credit_envelopes_started") or 0)
    if goal is not None:
        from .ai_goals import goal_credits_consumed

        cumulative_goal_consumed = await goal_credits_consumed(session, goal.id)
        goal.credits_consumed = cumulative_goal_consumed
        consumed_before_this_run = max(0, cumulative_goal_consumed - consumed)
        conservatively_committed = (
            consumed_before_this_run
            + max(consumed, admitted)
            + effective_credit_envelope
        )
        if conservatively_committed > goal.effective_credit_cap:
            raise HTTPException(status_code=409, detail={
                "code": "goal_call_budget_exhausted",
                "message": "The remaining effective Goal credit cap cannot admit another provider call.",
                "effective_goal_credit_cap": goal.effective_credit_cap,
                "goal_credits_consumed": cumulative_goal_consumed,
                "run_credit_envelopes_started": admitted,
            })
    if max(consumed, admitted) + effective_credit_envelope > initial_budget:
        raise HTTPException(status_code=409, detail={
            "code": "agent_run_call_budget_exhausted",
            "message": "The remaining run credit cap cannot admit another provider call.",
            "initial_credit_budget": initial_budget,
            "credits_consumed": consumed,
            "credit_envelopes_started": admitted,
        })
    release_gate = await admit_real_ai_release_provider_call(
        session,
        run,
        goal,
        resolved,
        payload,
        credit_envelope=effective_credit_envelope,
        token_envelope=token_envelope,
    )
    checkpoint["provider_credit_envelopes_started"] = admitted + effective_credit_envelope
    checkpoint["provider_calls_started"] = int(checkpoint.get("provider_calls_started") or 0) + 1
    pricing_rates: dict[str, str] = {}
    call_cost_envelope = Decimal("0")
    if run.credential_source == "platform":
        call_cost_envelope, pricing_rates = await provider_call_cost_reservation(
            session,
            provider=resolved.provider,
            model_name=resolved.model_name,
            token_envelope=token_envelope,
        )
        reservation = await require_agent_run_credit_reservation(session, run)
        unresolved_cost_envelopes = sum((
            _checkpoint_decimal({"cost": item.get("cost_envelope_usd")}, "cost")
            for item in checkpoint.get("provider_call_admissions", [])
            if isinstance(item, dict) and not item.get("usage_recorded")
        ), Decimal("0"))
        required_hold = unresolved_cost_envelopes + call_cost_envelope
        if reservation.reserved_amount < required_hold:
            raise HTTPException(status_code=403, detail={
                "code": "insufficient_credit_reservation_for_provider_call",
                "message": "Available AI credit cannot cover all admitted provider calls' worst-case cost.",
                "reserved_usd": str(reservation.reserved_amount),
                "required_usd": str(required_hold),
                "unresolved_cost_envelopes_usd": str(unresolved_cost_envelopes),
            })
    if release_gate is not None:
        call_cost_envelope = Decimal(release_gate["call_cost_envelope_usd"])
        pricing_rates = dict(release_gate["pricing_rates"])
    if exact_metering_required:
        checkpoint["provider_call_preparations"] = [
            item for item in checkpoint.get("provider_call_preparations", [])
            if item is not matched_preparation
        ]
    checkpoint["provider_cost_envelopes_started_usd"] = str(
        _checkpoint_decimal(checkpoint, "provider_cost_envelopes_started_usd")
        + call_cost_envelope
    )
    admissions = [
        item for item in checkpoint.get("provider_call_admissions", [])
        if isinstance(item, dict)
    ][-99:]
    admissions.append({
            "sequence": checkpoint["provider_calls_started"],
            "run_attempt": run.attempt,
            "step_key": payload.step_key,
            "role": payload.role,
            "provider": resolved.provider,
            "model_name": resolved.model_name,
            "counted_input_tokens": payload.input_tokens,
            "input_metering_allowance_tokens": (
                PROVIDER_INPUT_METERING_ALLOWANCE_TOKENS
            ),
            "input_token_limit": (
                payload.input_tokens + PROVIDER_INPUT_METERING_ALLOWANCE_TOKENS
                if payload.input_tokens is not None else 0
            ),
            "output_token_limit": payload.max_output_tokens or 0,
            "token_envelope": token_envelope,
            "credit_envelope": effective_credit_envelope,
            "cost_envelope_usd": str(call_cost_envelope),
            "pricing_rates": pricing_rates,
            "credential_source": run.credential_source,
            "credential_binding": resolved.credential_binding,
            "organization_ai_provider_connection_id": (
                str(organization_connection_id) if organization_connection_id else None
            ),
            "usage_recorded": False,
    })
    checkpoint["provider_call_admissions"] = admissions
    run.checkpoint = checkpoint
    counted_input_limit = (
        payload.input_tokens + PROVIDER_INPUT_METERING_ALLOWANCE_TOKENS
        if payload.input_tokens is not None
        else None
    )
    add_run_event(
        session,
        run,
        "agent_run.provider_call_admitted",
        message=f"Admitted {payload.role} provider call",
        data={
            "step_key": payload.step_key,
            "role": payload.role,
            "provider": resolved.provider,
            "model_name": resolved.model_name,
            "reasoning_effort": resolved.reasoning_effort,
            "selection_source": resolved.source,
            "credential_source": run.credential_source,
            "credit_envelope": effective_credit_envelope,
            "counted_input_tokens": payload.input_tokens,
            "input_metering_allowance_tokens": (
                PROVIDER_INPUT_METERING_ALLOWANCE_TOKENS
                if payload.input_tokens is not None
                else None
            ),
            "input_token_limit": counted_input_limit,
            "output_token_limit": payload.max_output_tokens,
            "token_envelope": token_envelope,
            "cost_envelope_usd": (
                str(release_gate["call_cost_envelope_usd"])
                if release_gate is not None else str(call_cost_envelope)
            ),
        },
    )
    await session.commit()
    return {
        **resolved.to_dict(),
        "model_selection_id": run.model_selection_id,
        "credential_source": run.credential_source,
        "step_key": payload.step_key,
        "credit_envelope": effective_credit_envelope,
        "provider_calls_started": checkpoint["provider_calls_started"],
        "credit_envelopes_started": checkpoint["provider_credit_envelopes_started"],
        "provider_token_count_calls_started": int(
            checkpoint.get("provider_token_count_calls_started") or 0
        ),
        "initial_credit_budget": initial_budget,
        "requires_token_envelope": exact_metering_required,
        "admission_complete": True,
        "release_gate": release_gate,
        "credential_binding": resolved.credential_binding,
        "organization_ai_provider_connection_id": (
            str(organization_connection_id) if organization_connection_id else None
        ),
    }


@router.post(
    "/agent-worker/runs/{run_id}/usage",
    dependencies=[Depends(require_worker_secret)],
)
async def ingest_agent_provider_usage(
    run_id: UUID,
    payload: AgentProviderUsageIngest,
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    """Record provider-billed usage immediately, before orchestration composition."""
    run = await session.scalar(
        select(AgentRun).where(AgentRun.id == run_id).with_for_update()
    )
    if not run:
        raise HTTPException(status_code=404, detail="Agent run not found")
    require_valid_lease(run, payload.lease_token)
    credits = await record_worker_usage_reports(session, run, payload.usage_reports)
    if payload.usage_reports:
        latest = payload.usage_reports[-1]
        run.provider = latest.provider.strip()
        run.model_name = latest.model_name.strip()
    add_run_event(
        session,
        run,
        "agent_run.usage_recorded",
        message=f"Recorded {credits} orchestration provider credit{'s' if credits != 1 else ''}",
        data={"credits": credits, "provider_requests": len(payload.usage_reports)},
    )
    await session.commit()
    return {
        "credits_recorded": credits,
        "usage": (await agent_run_usage_totals(session, [run.id])).get(run.id, {}),
    }


@router.post("/agent-worker/runs/{run_id}/complete", dependencies=[Depends(require_worker_secret)])
async def complete_agent_run(
    run_id: UUID,
    payload: AgentWorkerComplete,
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    content_broadcast: dict[str, Any] | None = None
    project_id = await session.scalar(
        select(AgentRun.project_id).where(AgentRun.id == run_id)
    )
    if project_id is None:
        raise HTTPException(status_code=404, detail="Agent run not found")
    project = await session.scalar(
        select(Project)
        .where(Project.id == project_id, Project.deleted_at.is_(None))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    run = await session.scalar(
        select(AgentRun)
        .where(AgentRun.id == run_id, AgentRun.project_id == project_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if not run:
        raise HTTPException(status_code=404, detail="Agent run not found")
    require_valid_lease(run, payload.lease_token)
    now = utc_now()

    credits_recorded = await record_worker_usage_reports(
        session, run, payload.usage_reports
    )
    if payload.usage_reports:
        latest_usage = payload.usage_reports[-1]
        run.provider = latest_usage.provider.strip()
        run.model_name = latest_usage.model_name.strip()
        add_run_event(
            session,
            run,
            "agent_run.usage_recorded",
            message=f"Recorded {credits_recorded} AI credit{'s' if credits_recorded != 1 else ''}",
            data={"credits": credits_recorded, "provider_requests": len(payload.usage_reports)},
        )

    billing_reconciliation_detail: dict[str, Any] | None = None
    try:
        await require_real_ai_release_usage_evidence(
            session,
            run,
            require_token_count_parity=payload.outcome != "failed",
        )
    except HTTPException as error:
        detail_code = (
            str(error.detail.get("code") or "")
            if isinstance(error.detail, dict) else ""
        )
        if payload.outcome != "failed" or detail_code.startswith("real_ai_release_"):
            raise
        billing_reconciliation_detail = (
            dict(error.detail) if isinstance(error.detail, dict)
            else {"code": "provider_usage_evidence_incomplete", "message": str(error.detail)}
        )

    run.lease_token_hash = None
    run.lease_expires_at = None
    run.result = payload.result
    run.error = payload.error.strip()

    if billing_reconciliation_detail is not None:
        await quarantine_unreconciled_provider_call(
            session, run, billing_reconciliation_detail
        )
        run.status = "failed"
        run.progress = 100
        run.finished_at = now
        run.worker_id = ""
        reconciliation_code = str(
            billing_reconciliation_detail.get("code")
            or "provider_usage_evidence_incomplete"
        )
        original_error = run.error
        run.error = (
            f"billing_reconciliation_required: {reconciliation_code}"
            + (f"; {original_error}" if original_error else "")
        )[:8000]
        add_run_event(
            session,
            run,
            "agent_run.billing_reconciliation_required",
            message="Provider dispatch has no complete billable usage evidence; customer funds remain held.",
            data=billing_reconciliation_detail,
        )
        if run.goal_id:
            goal = await session.get(AIGoal, run.goal_id)
            if goal is not None:
                goal.status = "failed"
                goal.active_slot = None
                goal.pause_reason = run.error
                session.add(AIGoalEvent(
                    goal_id=goal.id,
                    project_id=goal.project_id,
                    actor_id=None,
                    event_type="goal.billing_reconciliation_required",
                    message=run.error,
                    data={"agent_run_id": str(run.id), **billing_reconciliation_detail},
                ))
        await sync_run_message(session, run)
        await session.commit()
        await session.refresh(run)
        return await run_view(session, run, include_events=True)

    if run.goal_id:
        from .ai_goals import process_goal_worker_completion

        await process_goal_worker_completion(session, run, payload)
        await sync_run_message(session, run)
        await session.commit()
        await session.refresh(run)
        project_sequence = run.result.get("project_sequence") if isinstance(run.result, dict) else None
        if project_sequence:
            await connections.broadcast(run.project_id, {
                "type": "mcp.content.committed",
                "projectId": str(run.project_id),
                "projectSequence": project_sequence,
                "actorId": str(run.created_by_id),
                "operation": "goal_step",
            })
        return await run_view(session, run, include_events=True)

    worker_change_set = normalize_worker_change_set(payload)

    if payload.outcome == "failed":
        run.checkpoint = {
            key: value for key, value in (run.checkpoint or {}).items()
            if key in {
                "chat_mode", "context", "requested_model_name", "requested_provider",
                "reasoning_effort", "attachment_ids", "goal_id", "goal_step",
                "initial_credit_budget", "active_board_id", "viewed_board_id", "target_board_id", "board_target", "selected_skill_ids", "orchestration",
                "conversation_mode", "turn_route", "previous_turn", "explicit_document_artifact",
                "provider_credit_envelopes_started", "provider_calls_started",
                "provider_cost_envelopes_started_usd",
                "provider_token_count_calls_started",
                "provider_call_preparations", "provider_call_admissions",
                "retry_generation", "retry_parent_run_id", "retry_root_run_id",
            }
        }
        usage = (await agent_run_usage_totals(session, [run.id])).get(run.id, {})
        initial_budget = int((run.checkpoint or {}).get("initial_credit_budget") or run.credit_budget)
        consumed_budget = int(usage.get("execution_units" if run.credential_source == "organization" else "credits_consumed", 0))
        remaining_budget = max(0, initial_budget - consumed_budget)
        if (
            payload.retryable
            and run.attempt < run.max_attempts
            and usage.get("credits_reserved", 0) > 0
            and remaining_budget > 0
        ):
            run.credit_budget = min(run.credit_budget, remaining_budget)
            run.status = "queued"
            run.worker_id = ""
            add_run_event(
                session, run, "agent_run.requeued", message=run.error or "Worker attempt failed",
                data={
                    "attempt": run.attempt,
                    "max_attempts": run.max_attempts,
                    "remaining_credit_budget": remaining_budget,
                    "credit_budget": run.credit_budget,
                },
            )
        else:
            run.status = "failed"
            run.finished_at = now
            await release_agent_run_credits(session, run, "Agent run failed or exhausted its credit budget")
            add_run_event(session, run, "agent_run.failed", message=run.error or "Worker attempt failed")
    elif worker_change_set and (run.checkpoint or {}).get("chat_mode") in READ_ONLY_AI_MODES:
        read_only_mode = str((run.checkpoint or {}).get("chat_mode") or "advisor").title()
        run.result = {
            **payload.result,
            "proposal_ignored": True,
            "policy_notice": f"{read_only_mode} mode is read-only; the worker proposal was not created.",
        }
        run.status = "completed"
        run.progress = 100
        run.finished_at = now
        await release_agent_run_credits(session, run, "Advisor response completed without a project change")
        add_run_event(
            session,
            run,
            "agent_run.read_only_proposal_ignored",
            message=f"A worker proposal was ignored because {read_only_mode} mode is read-only",
            data={"operations": [item.operation for item in worker_change_set.operations]},
        )
        record_project_event(
            session,
            project_id=run.project_id,
            actor_id=run.created_by_id,
            event_type="ai_chat.read_only_proposal_ignored",
            entity_type="agent_run",
            entity_id=run.id,
            source="agent",
            data={
                "operations": [item.operation for item in worker_change_set.operations],
                "mode": read_only_mode.lower(),
            },
        )
    elif worker_change_set:
        proposal = await create_worker_change_proposal(
            session,
            run,
            worker_change_set,
            decision_by_id=run.created_by_id,
            decision_comment="Automatically applied by Agent mode",
            decided_at=now,
        )
        await release_agent_run_credits(session, run, "Agent provider turn completed; applying bounded mutation")
        creator = await session.get(User, run.created_by_id)
        base_version = await session.get(ProjectVersion, run.base_version_id)
        blocker = await agent_run_creator_blocker(session, run)
        apply_error = blocker or ""
        if not creator or not base_version or not project:
            apply_error = apply_error or "The Agent baseline or original creator is unavailable."
        if not apply_error and base_version and project:
            base_state = await reconstruct_version_state(session, base_version)
            current_state = await serialize_project_state(session, project)
            if current_state != base_state:
                apply_error = "The project changed after this Agent run started. Retry against the latest project state."

        mutation: dict[str, Any] | None = None
        applied: ProjectVersion | None = None
        if not apply_error and creator:
            try:
                async with session.begin_nested():
                    project_sequence = await next_project_sequence(session, run.project_id)
                    mutation = await apply_project_change_set_in_session(
                        session,
                        proposal,
                        project_sequence=project_sequence,
                    )
                    applied = await create_project_version(
                        session,
                        run.project_id,
                        creator,
                        f"Agent applied: {proposal.summary[:150]}",
                        commit=False,
                    )
                    applied.ai_provenance = {
                        "kind": "agent",
                        "agent_run_id": str(run.id),
                        "proposal_id": str(proposal.id),
                    }
                    await bind_bpmn_validation_to_version(
                        session,
                        mutation,
                        project_id=run.project_id,
                        version_id=applied.id,
                    )
            except (HTTPException, TypeError, ValueError) as error:
                apply_error = str(error.detail if isinstance(error, HTTPException) else error)

        if apply_error or mutation is None or applied is None:
            message = apply_error or "The Agent change could not be applied."
            proposal.status = "failed"
            proposal.result = {"error": message}
            await mark_change_set_failed(session, proposal, message)
            run.status = "failed"
            run.progress = 100
            run.error = message
            run.finished_at = now
            add_run_event(
                session,
                run,
                "agent_run.failed",
                message=message,
                data={
                    "proposal_id": str(proposal.id),
                    "operation": proposal.operation,
                    "domains": proposal.domains,
                },
            )
            record_project_event(
                session,
                project_id=run.project_id,
                actor_id=run.created_by_id,
                event_type="change_proposal.failed",
                entity_type="change_proposal",
                entity_id=proposal.id,
                source="agent",
                data={
                    "operation": proposal.operation,
                    "domains": proposal.domains,
                    "error": message,
                    "agent_run_id": str(run.id),
                },
            )
        else:
            proposal.status = "applied"
            proposal.result = {
                "mutation": mutation,
                "before_version_id": str(base_version.id),
                "applied_version_id": str(applied.id),
            }
            run.status = "completed"
            run.progress = 100
            run.finished_at = now
            run.result = {
                **payload.result,
                "proposal_id": str(proposal.id),
                "applied_version_id": str(applied.id),
                "project_sequence": project_sequence,
                "target_board_id": str((mutation.get("resolvedReferences") or {}).get("new_board") or (run.checkpoint or {}).get("target_board_id") or "") or None,
            }
            add_run_event(
                session,
                run,
                "agent_run.completed",
                message="Agent change applied automatically",
                data={"proposal_id": str(proposal.id), "applied_version_id": str(applied.id)},
            )
            record_project_event(
                session,
                project_id=run.project_id,
                actor_id=run.created_by_id,
                event_type="change_proposal.applied",
                entity_type="change_proposal",
                entity_id=proposal.id,
                source="agent",
                request_id=proposal.idempotency_key,
                data={
                    "operation": proposal.operation,
                    "domains": proposal.domains,
                    "summary": proposal.summary,
                    "agent_run_id": str(run.id),
                    "applied_version_id": str(applied.id),
                },
            )
            content_broadcast = {
                "type": "mcp.content.committed",
                "projectId": str(run.project_id),
                "projectSequence": project_sequence,
                "actorId": str(run.created_by_id),
                "operation": proposal.operation,
                "domains": proposal.domains,
            }
    else:
        run.status = "completed"
        run.progress = 100
        run.finished_at = now
        await release_agent_run_credits(session, run, "Provider work completed")
        add_run_event(session, run, "agent_run.completed", message="Worker completed without a project change")

    await sync_run_message(session, run)
    await session.commit()
    await session.refresh(run)
    if content_broadcast:
        await connections.broadcast(run.project_id, content_broadcast)
    return await run_view(session, run, include_events=True)
