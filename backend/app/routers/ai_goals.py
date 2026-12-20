from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import case, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..ai_access import require_member_ai_access
from ..ai_model_catalog import has_active_exact_pricing, selection_id
from ..ai_provider_credentials import AIProviderCredentialError, decrypt_provider_credential
from ..audit import record_project_event
from ..bpmn import evaluate_bpmn_goal_completion_gate
from ..change_sets import (
    apply_project_change_set_in_session,
    bind_bpmn_validation_to_version,
    bind_restored_bpmn_definitions_to_version,
    create_worker_change_proposal,
    mark_change_set_failed,
    normalize_worker_change_set,
)
from ..database import get_session
from ..dependencies import get_current_user, project_role, require_project_role
from ..entitlements import (
    agent_run_usage_totals,
    release_agent_run_credits,
    reserve_agent_run_credits,
)
from ..events import next_project_sequence
from ..models import (
    AIConversation,
    AIGoal,
    AIGoalEvent,
    AIMessage,
    AIModelCatalogEntry,
    AIProviderConfiguration,
    AIUsageEvent,
    AgentRun,
    AgentRunEvent,
    Board,
    BpmnDefinition,
    Project,
    ProjectChangeProposal,
    ProjectVersion,
    ProjectVersionReview,
    User,
)
from ..organization_ai import OrganizationAIError, resolve_organization_ai_model
from ..project_versions import (
    create_project_version,
    reconstruct_version_state,
    restore_project_state,
    serialize_project_state,
)
from ..schemas import AIChatSend, AIGoalCreate, AIGoalResume, AIGoalUndo
from .ai_admin import (
    available_platform_model_names,
    organization_policy_for_project,
    platform_config,
    project_config,
    project_config_view,
)


router = APIRouter(prefix="/projects", tags=["AI goals"])

ACTIVE_GOAL_RUN_STATUSES = ("queued", "leased", "running")
MANAGE_GOAL_ROLES = {"administrator", "owner"}


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def goal_provenance(goal: AIGoal, kind: str, **details: Any) -> dict[str, Any]:
    return {
        "source": "goal",
        "kind": kind,
        "goal_id": str(goal.id),
        "provider": goal.provider,
        "model_name": goal.model_name,
        "model_selection_id": goal.model_selection_id,
        "credential_source": goal.credential_source,
        "reasoning_effort": goal.reasoning_effort,
        **details,
    }


def add_goal_event(
    session: AsyncSession,
    goal: AIGoal,
    event_type: str,
    *,
    actor_id: UUID | None = None,
    message: str = "",
    data: dict[str, Any] | None = None,
) -> None:
    session.add(AIGoalEvent(
        goal_id=goal.id,
        project_id=goal.project_id,
        actor_id=actor_id,
        event_type=event_type,
        message=message,
        data=data or {},
    ))


def add_goal_run_event(
    session: AsyncSession,
    run: AgentRun,
    event_type: str,
    *,
    message: str = "",
    data: dict[str, Any] | None = None,
) -> None:
    session.add(AgentRunEvent(
        run_id=run.id,
        project_id=run.project_id,
        actor_id=None,
        event_type=event_type,
        message=message,
        data=data or {},
    ))


async def goal_credits_consumed(session: AsyncSession, goal_id: UUID) -> int:
    value = await session.scalar(
        select(func.coalesce(func.sum(case(
            (AIGoal.credential_source == "organization", AIUsageEvent.execution_units),
            else_=AIUsageEvent.consumed_credits,
        )), 0))
        .join(AgentRun, AgentRun.id == AIUsageEvent.agent_run_id)
        .join(AIGoal, AIGoal.id == AgentRun.goal_id)
        .where(AIGoal.id == goal_id)
    )
    return int(value or 0)


async def goal_has_intervening_changes(session: AsyncSession, goal: AIGoal) -> bool:
    reference_id = goal.final_version_id or goal.last_project_version_id
    reference = await session.get(ProjectVersion, reference_id)
    if not reference:
        return True
    project = await session.get(Project, goal.project_id)
    if not project or project.deleted_at:
        return True
    if await serialize_project_state(session, project) != await reconstruct_version_state(session, reference):
        return True
    newer = await session.scalar(select(ProjectVersion.id).where(
        ProjectVersion.project_id == goal.project_id,
        ProjectVersion.sequence > reference.sequence,
        (ProjectVersion.goal_id.is_(None)) | (ProjectVersion.goal_id != goal.id),
    ).limit(1))
    return newer is not None


async def goal_view(
    session: AsyncSession,
    goal: AIGoal,
    *,
    include_events: bool = False,
) -> dict[str, Any]:
    consumed = await goal_credits_consumed(session, goal.id)
    current_policy = await _effective_goal_policy(session, None, goal.project_id)
    current_user_cap = (
        goal.user_credit_cap
        if goal.user_credit_cap is not None
        else current_policy["max_credit_budget"]
    )
    visible_effective_cap = min(current_policy["max_credit_budget"], current_user_cap)
    undoable = goal.status in {"paused", "budget_limited", "awaiting_review", "completed", "failed", "cancelled"}
    undo_confirmation = await goal_has_intervening_changes(session, goal) if undoable else False
    lead_review = await session.get(ProjectVersionReview, goal.review_id) if goal.review_id else None
    lead_reviewer = await session.get(User, lead_review.reviewer_id) if lead_review else None
    payload: dict[str, Any] = {
        "id": str(goal.id),
        "project_id": str(goal.project_id),
        "conversation_id": str(goal.conversation_id),
        "creator_id": str(goal.created_by_id),
        "status": goal.status,
        "objective": goal.objective,
        "provider": goal.provider,
        "model_name": goal.model_name,
        "reasoning_effort": goal.reasoning_effort,
        "user_credit_cap": goal.user_credit_cap,
        "effective_credit_cap": visible_effective_cap,
        "credits_consumed": consumed,
        "credits_remaining": max(0, visible_effective_cap - consumed),
        "pre_goal_version_id": str(goal.pre_goal_version_id),
        "last_project_version_id": str(goal.last_project_version_id),
        "final_version_id": str(goal.final_version_id) if goal.final_version_id else None,
        "last_run_id": str(goal.last_run_id) if goal.last_run_id else None,
        "review_id": str(goal.review_id) if goal.review_id else None,
        "lead_review_id": str(goal.review_id) if goal.review_id else None,
        "lead_reviewer": ({
            "id": str(lead_reviewer.id),
            "display_name": lead_reviewer.display_name,
            "email": lead_reviewer.email,
        } if lead_reviewer else None),
        "step_count": goal.step_count,
        "no_progress_count": goal.no_progress_count,
        "latest_evidence": list(goal.latest_evidence or []),
        "pause_reason": goal.pause_reason,
        "can_pause": goal.status == "active",
        "can_resume": goal.status in {"paused", "budget_limited"},
        "can_cancel": goal.status in {"active", "paused", "budget_limited", "awaiting_review"},
        "can_undo": undoable,
        "undo_requires_confirmation": undo_confirmation,
        "started_at": goal.started_at.isoformat(),
        "completed_at": goal.completed_at.isoformat() if goal.completed_at else None,
        "cancelled_at": goal.cancelled_at.isoformat() if goal.cancelled_at else None,
        "undone_at": goal.undone_at.isoformat() if goal.undone_at else None,
        "created_at": goal.created_at.isoformat(),
        "updated_at": goal.updated_at.isoformat(),
    }
    if include_events:
        events = list(await session.scalars(select(AIGoalEvent).where(
            AIGoalEvent.goal_id == goal.id,
        ).order_by(AIGoalEvent.created_at, AIGoalEvent.id)))
        payload["events"] = [{
            "id": str(event.id),
            "event_type": event.event_type,
            "message": event.message,
            "data": event.data,
            "created_at": event.created_at.isoformat(),
        } for event in events]
    return payload


async def _owned_goal(
    session: AsyncSession,
    project_id: UUID,
    goal_id: UUID,
    user: User,
    *,
    lock: bool = False,
) -> tuple[AIGoal, str]:
    role = await require_project_role(session, project_id, user)
    if lock:
        project = await session.scalar(
            select(Project)
            .where(Project.id == project_id, Project.deleted_at.is_(None))
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found")
    statement = select(AIGoal).where(AIGoal.id == goal_id, AIGoal.project_id == project_id)
    goal = await session.scalar(statement.with_for_update() if lock else statement)
    if not goal:
        raise HTTPException(status_code=404, detail="AI Goal not found")
    if goal.created_by_id != user.id and role not in MANAGE_GOAL_ROLES:
        raise HTTPException(status_code=404, detail="AI Goal not found")
    return goal, role


async def _effective_goal_policy(session: AsyncSession, goal: AIGoal | None, project_id: UUID) -> dict[str, Any]:
    platform = await platform_config(session)
    project = await project_config(session, project_id)
    policy = project_config_view(
        project,
        platform,
        await organization_policy_for_project(session, project_id),
    )
    if goal:
        user_cap = goal.user_credit_cap if goal.user_credit_cap is not None else policy["max_credit_budget"]
        goal.effective_credit_cap = min(policy["max_credit_budget"], user_cap)
    return policy


def _goal_model_policy_blocker(
    policy: dict[str, Any],
    *,
    provider: str,
    model_name: str,
    model_selection_id: str = "",
) -> str | None:
    """Fail closed when a durable Goal's exact model leaves project policy."""
    allowed_ids = {
        str(value).strip()
        for value in (policy.get("allowed_model_ids") or [])
        if str(value).strip()
    }
    if not allowed_ids:
        # Legacy project configuration stored unqualified OpenAI model names.
        allowed_ids = {
            selection_id("openai", str(value).strip())
            for value in (policy.get("allowed_model_names") or [])
            if str(value).strip()
        }
    if allowed_ids and (model_selection_id or selection_id(provider, model_name)) not in allowed_ids:
        return "The Goal model is no longer allowed by this project's AI policy."
    return None


async def _goal_blocker(session: AsyncSession, goal: AIGoal) -> str | None:
    role = await project_role(session, goal.project_id, goal.created_by_id)
    if role not in {"editor", "administrator", "owner"}:
        return "The Goal creator no longer has project editor access."
    try:
        await require_member_ai_access(session, goal.project_id, goal.created_by_id, goal=True)
    except HTTPException as error:
        detail = error.detail if isinstance(error.detail, dict) else {}
        return str(detail.get("message") or error.detail)
    policy = await _effective_goal_policy(session, goal, goal.project_id)
    if not policy["is_enabled"] or "goal" not in policy["allowed_modes"]:
        return "Goal mode is no longer enabled by the effective AI policy."
    model_policy_blocker = _goal_model_policy_blocker(
        policy,
        provider=goal.provider,
        model_name=goal.model_name,
        model_selection_id=goal.model_selection_id,
    )
    if model_policy_blocker:
        return model_policy_blocker

    if goal.credential_source == "organization":
        try:
            await resolve_organization_ai_model(
                session,
                project_id=goal.project_id,
                selection_id=goal.model_selection_id,
                reasoning_effort=goal.reasoning_effort,
            )
        except OrganizationAIError as error:
            return str(error)
        return None

    provider_configuration = await session.scalar(select(AIProviderConfiguration).where(
        AIProviderConfiguration.provider == goal.provider,
    ))
    if not provider_configuration or not provider_configuration.is_active:
        return "The Goal provider is no longer active."
    if not provider_configuration.encrypted_api_key:
        return "The Goal provider credential is no longer configured."
    try:
        if not decrypt_provider_credential(provider_configuration.encrypted_api_key).strip():
            return "The Goal provider credential is no longer configured."
    except AIProviderCredentialError:
        return "The Goal provider credential can no longer be decrypted."

    entry = await session.scalar(select(AIModelCatalogEntry).where(
        AIModelCatalogEntry.provider == goal.provider,
        AIModelCatalogEntry.model_id == goal.model_name,
    ))
    catalog_exists = await session.scalar(select(AIModelCatalogEntry.id).limit(1))
    if entry:
        if entry.status != "approved" or not entry.is_available:
            return "The Goal model is no longer approved and available."
        if not await has_active_exact_pricing(session, entry.provider, entry.model_id):
            return "The Goal model no longer has active exact pricing."
    elif catalog_exists:
        return "The Goal model is not in the approved model catalogue."
    else:
        platform = await platform_config(session)
        if goal.model_name not in available_platform_model_names(platform):
            return "The Goal model is no longer available."
    return None


async def _project_matches_goal_version(session: AsyncSession, goal: AIGoal) -> bool:
    version = await session.get(ProjectVersion, goal.last_project_version_id)
    project = await session.get(Project, goal.project_id)
    if not version or not project or project.deleted_at:
        return False
    expected = await reconstruct_version_state(
        session,
        version,
        hydrate_bpmn_authority=False,
    )
    current = await serialize_project_state(session, project)
    return current == expected


async def _bounded_goal_history(session: AsyncSession, conversation_id: UUID) -> str:
    messages = list(await session.scalars(select(AIMessage).where(
        AIMessage.conversation_id == conversation_id,
    ).order_by(AIMessage.created_at.desc(), AIMessage.id.desc()).limit(12)))
    run_ids = [message.agent_run_id for message in messages if message.agent_run_id]
    runs = list(await session.scalars(select(AgentRun).where(
        AgentRun.id.in_(run_ids),
    ))) if run_ids else []
    runs_by_id = {run.id: run for run in runs}
    turns: list[str] = []
    for message in reversed(messages):
        content = message.content.strip()
        run = runs_by_id.get(message.agent_run_id) if message.agent_run_id else None
        if not content and run:
            summary = run.result.get("summary") if isinstance(run.result, dict) else None
            content = str(summary or (run.error if run.status == "failed" else "")).strip()
        if content:
            turns.append(f"{message.role.title()}: {content[:4000]}")
    return "\n".join(turns)[:24_000]


async def _queue_goal_run(
    session: AsyncSession,
    goal: AIGoal,
    *,
    reason: str,
) -> AgentRun | None:
    blocker = await _goal_blocker(session, goal)
    if blocker:
        goal.status = "paused"
        goal.pause_reason = blocker
        add_goal_event(session, goal, "goal.paused", message=blocker, data={"reason": "policy"})
        return None
    if not await _project_matches_goal_version(session, goal):
        goal.status = "paused"
        goal.pause_reason = "The project changed outside this Goal. Review the changes before resuming."
        add_goal_event(session, goal, "goal.paused", message=goal.pause_reason, data={"reason": "project_conflict"})
        return None
    active_run = await session.scalar(select(AgentRun.id).where(
        AgentRun.goal_id == goal.id,
        AgentRun.status.in_(ACTIVE_GOAL_RUN_STATUSES),
    ).limit(1))
    if active_run:
        return None
    consumed = await goal_credits_consumed(session, goal.id)
    goal.credits_consumed = consumed
    remaining = goal.effective_credit_cap - consumed
    if remaining <= 0:
        goal.status = "budget_limited"
        goal.pause_reason = "The Goal reached its total credit cap."
        add_goal_event(session, goal, "goal.budget_limited", message=goal.pause_reason)
        return None
    policy = await _effective_goal_policy(session, goal, goal.project_id)
    per_run_budget = min(policy["max_credit_budget"], remaining)
    step = goal.step_count + 1
    history = await _bounded_goal_history(session, goal.conversation_id)
    prior_run = await session.get(AgentRun, goal.last_run_id) if goal.last_run_id else None
    prior_checkpoint = prior_run.checkpoint if prior_run and isinstance(prior_run.checkpoint, dict) else {}
    conversation = await session.get(AIConversation, goal.conversation_id)
    conversation_context = conversation.context if conversation and isinstance(conversation.context, dict) else {}
    raw_board_target = prior_checkpoint.get("board_target") or conversation_context.get("board_target")
    board_target = dict(raw_board_target) if isinstance(raw_board_target, dict) else {}
    prior_result = prior_run.result if prior_run and isinstance(prior_run.result, dict) else {}
    resolved_prior_target_id = str(prior_result.get("target_board_id") or "").strip()
    if board_target.get("kind") == "new_board" and resolved_prior_target_id:
        try:
            resolved_board = await session.get(Board, UUID(resolved_prior_target_id))
        except ValueError:
            resolved_board = None
        if resolved_board and resolved_board.project_id == goal.project_id and resolved_board.deleted_at is None:
            board_target = {
                **board_target,
                "kind": "existing_board",
                "board_id": str(resolved_board.id),
                "board_name": resolved_board.name,
                "reason": "Continue the Goal on the board created by its preceding turn.",
                "evidence": ["goal_created_board_provenance"],
            }
    target_board_id = str(
        resolved_prior_target_id
        or prior_checkpoint.get("target_board_id")
        or board_target.get("board_id")
        or prior_checkpoint.get("active_board_id")
        or (conversation.active_board_id if conversation else "")
        or ""
    ).strip() or None
    viewed_board_id = str(
        prior_checkpoint.get("viewed_board_id")
        or (conversation.active_board_id if conversation else "")
        or ""
    ).strip() or None
    instructions = "\n\n".join(filter(None, [
        "Durable Goal mode. Pursue the objective autonomously using at most one supported mutation this turn.",
        f"Goal ID: {goal.id}",
        f"Objective: {goal.objective}",
        f"Step: {step}",
        f"Remaining total Goal credits before this turn: {remaining}",
        "Return goal_status as in_progress, needs_input, objective_met, or failed; meaningful_progress; next_action; and evidence. Evidence must use current project-state references such as version:<id>, project:<id>, board:<id>, model_object:<id>, or document:<id>. Never claim objective_met while returning a mutation.",
        "Prior conversation turns (oldest to newest):\n" + history if history else "",
        (
            "Board targeting decision: " + str(board_target)
            if board_target
            else ""
        ),
        "Continuation reason: " + reason,
    ]))
    run = AgentRun(
        project_id=goal.project_id,
        created_by_id=goal.created_by_id,
        conversation_id=goal.conversation_id,
        goal_id=goal.id,
        goal_step=step,
        base_version_id=goal.last_project_version_id,
        title=f"Goal: {goal.objective[:190]}",
        instructions=instructions,
        provider=goal.provider,
        model_name=goal.model_name,
        model_selection_id=goal.model_selection_id,
        credential_source=goal.credential_source,
        organization_ai_provider_connection_id=goal.organization_ai_provider_connection_id,
        reasoning_effort=goal.reasoning_effort,
        credit_budget=per_run_budget,
        checkpoint={
            "chat_mode": "goal",
            "goal_id": str(goal.id),
            "goal_step": step,
            "requested_model_name": goal.model_name,
            "requested_provider": goal.provider,
            "model_selection_id": goal.model_selection_id,
            "credential_source": goal.credential_source,
            "reasoning_effort": goal.reasoning_effort,
            "initial_credit_budget": per_run_budget,
            "viewed_board_id": viewed_board_id,
            "active_board_id": target_board_id or viewed_board_id,
            "target_board_id": target_board_id,
            "board_target": board_target,
        },
    )
    session.add(run)
    await session.flush()
    await reserve_agent_run_credits(session, run, actor_id=goal.created_by_id, reason="Goal continuation queued")
    session.add(AIMessage(
        conversation_id=goal.conversation_id,
        project_id=goal.project_id,
        created_by_id=None,
        agent_run_id=run.id,
        role="assistant",
        content="",
        status="queued",
        attachment_ids=[],
    ))
    add_goal_run_event(session, run, "agent_run.queued", message="Goal continuation queued", data={
        "goal_id": str(goal.id), "goal_step": step,
    })
    goal.last_run_id = run.id
    add_goal_event(session, goal, "goal.continuation_queued", message=reason, data={
        "agent_run_id": str(run.id), "goal_step": step, "credit_budget": per_run_budget,
    })
    return run


async def start_goal_for_conversation(
    session: AsyncSession,
    project_id: UUID,
    conversation: AIConversation,
    user: User,
    *,
    objective: str,
    user_credit_cap: int | None,
    reasoning_effort: str | None = None,
    attachment_ids: list[UUID] | None = None,
) -> AIGoal:
    role = await require_project_role(session, project_id, user, "editor")
    if role not in {"editor", "administrator", "owner"}:
        raise HTTPException(status_code=403, detail="Goal mode requires project editor access")
    await require_member_ai_access(session, project_id, user.id, goal=True)
    if conversation.project_id != project_id or conversation.created_by_id != user.id:
        raise HTTPException(status_code=404, detail="AI conversation not found")
    if conversation.mode != "goal":
        raise HTTPException(status_code=409, detail="Select Goal mode before starting a Goal")
    active = await session.scalar(select(AIGoal).where(
        AIGoal.project_id == project_id,
        AIGoal.active_slot.is_(True),
    ).with_for_update())
    if active:
        raise HTTPException(status_code=409, detail={
            "code": "active_goal_exists",
            "message": "This project already has an unfinished Goal.",
            "goal_id": str(active.id),
        })
    policy = await _effective_goal_policy(session, None, project_id)
    if not policy["is_enabled"] or "goal" not in policy["allowed_modes"]:
        raise HTTPException(status_code=403, detail="Goal mode is disabled for this project")
    effective_cap = min(policy["max_credit_budget"], user_credit_cap or policy["max_credit_budget"])
    selected_provider = conversation.provider or policy["provider"]
    selected_model = conversation.model_name or policy["model_name"]
    selected_effort = reasoning_effort if reasoning_effort is not None else conversation.reasoning_effort
    # The dedicated Goal endpoint must use the same provider-qualified model,
    # catalogue, exact-pricing, and Depth validation as ordinary chat sends.
    from .ai_chat import validate_model_selection

    selected = await validate_model_selection(
        session,
        await project_config(session, project_id),
        model_selection_id=conversation.model_selection_id or None,
        provider=selected_provider,
        model_name=selected_model,
        reasoning_effort=selected_effort,
    )
    baseline = await create_project_version(
        session,
        project_id,
        user,
        f"Before Goal: {objective[:150]}",
        commit=False,
    )
    goal = AIGoal(
        id=uuid4(),
        project_id=project_id,
        conversation_id=conversation.id,
        created_by_id=user.id,
        objective=objective.strip(),
        provider=selected.provider,
        model_name=selected.model_name,
        model_selection_id=selected.selection_id,
        credential_source=selected.credential_source,
        organization_ai_provider_connection_id=selected.connection_id,
        reasoning_effort=selected.reasoning_effort,
        user_credit_cap=user_credit_cap,
        effective_credit_cap=effective_cap,
        pre_goal_version_id=baseline.id,
        last_project_version_id=baseline.id,
    )
    session.add(goal)
    await session.flush()
    baseline.goal_id = goal.id
    baseline.ai_provenance = goal_provenance(goal, "pre_goal")
    session.add(AIMessage(
        conversation_id=conversation.id,
        project_id=project_id,
        created_by_id=user.id,
        role="user",
        content=objective.strip(),
        status="complete",
        attachment_ids=[str(value) for value in (attachment_ids or [])],
    ))
    add_goal_event(session, goal, "goal.started", actor_id=user.id, message="Goal started", data={
        "effective_credit_cap": effective_cap,
        "pre_goal_version_id": str(baseline.id),
    })
    record_project_event(
        session,
        project_id=project_id,
        actor_id=user.id,
        event_type="ai_goal.started",
        entity_type="ai_goal",
        entity_id=goal.id,
        source="user",
        data={
            "objective": goal.objective,
            "pre_goal_version_id": str(baseline.id),
            "effective_credit_cap": effective_cap,
        },
    )
    await _queue_goal_run(session, goal, reason="Initial Goal turn")
    return goal


async def handle_goal_chat_message(
    session: AsyncSession,
    project_id: UUID,
    conversation: AIConversation,
    payload: AIChatSend,
    user: User,
) -> dict[str, Any]:
    goal = await session.scalar(select(AIGoal).where(
        AIGoal.project_id == project_id,
        AIGoal.active_slot.is_(True),
    ).with_for_update())
    if goal is None:
        requested_cap = payload.credit_budget if "credit_budget" in payload.model_fields_set else None
        try:
            await start_goal_for_conversation(
                session,
                project_id,
                conversation,
                user,
                objective=payload.content,
                user_credit_cap=requested_cap,
                reasoning_effort=conversation.reasoning_effort,
                attachment_ids=payload.attachment_ids,
            )
        except IntegrityError as error:
            await session.rollback()
            raise HTTPException(status_code=409, detail={"code": "active_goal_exists"}) from error
    else:
        if goal.conversation_id != conversation.id:
            raise HTTPException(status_code=409, detail={
                "code": "active_goal_exists",
                "goal_id": str(goal.id),
            })
        session.add(AIMessage(
            conversation_id=conversation.id,
            project_id=project_id,
            created_by_id=user.id,
            role="user",
            content=payload.content.strip(),
            status="complete",
            attachment_ids=[str(value) for value in payload.attachment_ids],
        ))
        if goal.status in {"active", "awaiting_review"}:
            goal.status = "paused"
            goal.pause_reason = f"User feedback to address: {payload.content.strip()[:4000]}"
            await _cancel_queued_goal_runs(session, goal, reason=goal.pause_reason)
            add_goal_event(session, goal, "goal.paused", actor_id=user.id, message=goal.pause_reason, data={
                "reason": "user_input",
            })
    await session.commit()
    await session.refresh(conversation)
    from .ai_chat import conversation_view

    return await conversation_view(session, conversation)


async def _cancel_queued_goal_runs(session: AsyncSession, goal: AIGoal, *, reason: str) -> None:
    runs = list(await session.scalars(select(AgentRun).where(
        AgentRun.goal_id == goal.id,
        AgentRun.status == "queued",
    ).with_for_update()))
    for run in runs:
        run.status = "cancelled"
        run.finished_at = utc_now()
        await release_agent_run_credits(session, run, reason)
        add_goal_run_event(session, run, "agent_run.cancelled", message=reason)


async def pause_goal_for_read_only_turn(
    session: AsyncSession,
    *,
    project_id: UUID,
    conversation: AIConversation,
    user: User,
    reason: str,
) -> AIGoal | None:
    """Pause the active Goal before answering/planning outside its mutation loop."""
    goal = await session.scalar(select(AIGoal).where(
        AIGoal.project_id == project_id,
        AIGoal.conversation_id == conversation.id,
        AIGoal.active_slot.is_(True),
    ).with_for_update())
    if goal is None:
        return None
    if goal.status in {"active", "awaiting_review"}:
        goal.status = "paused"
        goal.pause_reason = reason[:2000]
        await _cancel_queued_goal_runs(session, goal, reason=goal.pause_reason)
        add_goal_event(
            session,
            goal,
            "goal.paused",
            actor_id=user.id,
            message=goal.pause_reason,
            data={"reason": "read_only_turn", "explicit_resume_required": True},
        )
    return goal


async def handle_goal_control_chat_message(
    session: AsyncSession,
    *,
    project_id: UUID,
    conversation: AIConversation,
    payload: AIChatSend,
    user: User,
) -> dict[str, Any]:
    """Apply an explicit pause/resume/cancel control without sending it to a model."""
    text = payload.content.strip()
    words = text.casefold().split()
    verb = words[1] if words[:1] == ["please"] and len(words) > 1 else (words[0] if words else "")
    verb = verb.rstrip(".!?")
    goal = await session.scalar(select(AIGoal).where(
        AIGoal.project_id == project_id,
        AIGoal.conversation_id == conversation.id,
        AIGoal.active_slot.is_(True),
    ).with_for_update())
    response = "There is no active Goal in this conversation."
    if goal is not None and verb == "pause":
        if goal.status in {"active", "awaiting_review"}:
            goal.status = "paused"
            goal.pause_reason = "Paused by explicit chat control."
            await _cancel_queued_goal_runs(session, goal, reason=goal.pause_reason)
            add_goal_event(
                session, goal, "goal.paused", actor_id=user.id, message=goal.pause_reason,
                data={"reason": "chat_control", "explicit_resume_required": True},
            )
        response = "The Goal is paused. It will remain paused until you explicitly resume it."
    elif goal is not None and verb in {"resume", "continue"}:
        if goal.status != "paused":
            response = f"The Goal cannot be resumed from its current `{goal.status}` state."
        elif await session.scalar(select(AgentRun.id).where(
            AgentRun.goal_id == goal.id,
            AgentRun.status.in_(("leased", "running")),
        ).limit(1)):
            response = "The Goal cannot resume until its in-flight turn reaches a safe boundary."
        elif await goal_credits_consumed(session, goal.id) >= goal.effective_credit_cap:
            response = "Increase the Goal credit cap before resuming. The Goal remains paused."
        else:
            feedback = goal.pause_reason.strip()
            goal.status = "active"
            goal.pause_reason = ""
            if goal.final_version_id:
                goal.final_version_id = None
                goal.review_id = None
            add_goal_event(
                session, goal, "goal.resumed", actor_id=user.id, message="Goal resumed",
                data={"reason": "chat_control", "effective_credit_cap": goal.effective_credit_cap},
            )
            await _queue_goal_run(
                session,
                goal,
                reason=(
                    "Explicit Resume after a read-only or feedback pause"
                    + (f". Feedback to address: {feedback[:4000]}" if feedback else "")
                ),
            )
            response = "The Goal has resumed from its last verified project state."
    elif goal is not None and verb in {"cancel", "stop"}:
        if goal.status not in {"completed", "cancelled", "undone"}:
            goal.status = "cancelled"
            goal.active_slot = None
            goal.cancelled_at = utc_now()
            goal.pause_reason = "Cancelled by explicit chat control."
            await _cancel_queued_goal_runs(session, goal, reason=goal.pause_reason)
            add_goal_event(
                session, goal, "goal.cancelled", actor_id=user.id, message=goal.pause_reason,
                data={"reason": "chat_control"},
            )
        response = "The Goal is cancelled. Existing project changes were preserved."

    session.add_all([
        AIMessage(
            conversation_id=conversation.id,
            project_id=project_id,
            created_by_id=user.id,
            role="user",
            content=text,
            status="complete",
            attachment_ids=[str(item) for item in payload.attachment_ids],
        ),
        AIMessage(
            conversation_id=conversation.id,
            project_id=project_id,
            created_by_id=None,
            role="assistant",
            content=response,
            status="complete",
            attachment_ids=[],
        ),
    ])
    await session.commit()
    await session.refresh(conversation)
    from .ai_chat import conversation_view

    return await conversation_view(session, conversation)


def _normalized_goal_evidence(value: Any) -> list[dict[str, str]]:
    if not isinstance(value, list):
        return []
    result: list[dict[str, str]] = []
    for item in value[:50]:
        if isinstance(item, dict):
            claim = str(item.get("claim") or "").strip()
            reference = str(item.get("project_state_ref") or item.get("ref") or "").strip()
        else:
            claim, reference = str(item).strip(), ""
        if claim and reference:
            result.append({"claim": claim[:1000], "project_state_ref": reference[:300]})
    return result


def _bpmn_goal_completion_scope(
    run: AgentRun,
    result: dict[str, Any],
    evidence: list[dict[str, str]],
) -> tuple[bool, set[UUID]]:
    """Return whether BPMN was routed and the canonical definitions it evidenced.

    Provider text is never used for this decision.  Only the durable router/Goal
    metadata and canonical evidence-reference namespace can activate the gate.
    """

    domains: set[str] = set()

    def add_domains(value: Any) -> None:
        if isinstance(value, list):
            domains.update(str(item).strip() for item in value if str(item).strip())

    progress = result.get("goal_progress")
    if isinstance(progress, dict):
        add_domains(progress.get("order"))
        for field in ("verified", "pending"):
            value = progress.get(field)
            if isinstance(value, dict):
                domains.update(str(item).strip() for item in value if str(item).strip())
            else:
                add_domains(value)
    orchestration = result.get("orchestration")
    if isinstance(orchestration, dict):
        routing = orchestration.get("routing")
        if isinstance(routing, dict):
            for field in ("selected_domains", "detected_domains", "goal_domain_order"):
                add_domains(routing.get(field))
    checkpoint = run.checkpoint if isinstance(run.checkpoint, dict) else {}
    checkpoint_orchestration = checkpoint.get("orchestration")
    if isinstance(checkpoint_orchestration, dict):
        routing = checkpoint_orchestration.get("router_metadata")
        if isinstance(routing, dict):
            for field in ("selected_domains", "detected_domains", "goal_domain_order"):
                add_domains(routing.get(field))

    definition_ids: set[UUID] = set()
    for item in evidence:
        reference = item.get("project_state_ref", "")
        prefix, separator, raw_id = reference.partition(":")
        if prefix != "bpmn_definition" or not separator:
            continue
        domains.add("bpmn")
        try:
            definition_ids.add(UUID(raw_id))
        except ValueError:
            # Keep the BPMN gate active.  An empty/missing ID set fails closed.
            continue
    return "bpmn" in domains, definition_ids


def _changed_bpmn_definition_ids(
    before_state: dict[str, Any],
    current_state: dict[str, Any],
) -> set[UUID]:
    """Derive the complete BPMN definition/canvas write set from snapshots."""
    before_sections = before_state.get("sections", {})
    current_sections = current_state.get("sections", {})
    before_rows = before_sections.get("bpmn_definitions", {})
    current_rows = current_sections.get("bpmn_definitions", {})
    if (
        not isinstance(before_sections, dict)
        or not isinstance(current_sections, dict)
        or not isinstance(before_rows, dict)
        or not isinstance(current_rows, dict)
    ):
        raise ValueError("The Goal BPMN version scope is not a valid project snapshot.")
    changed: set[UUID] = set()
    for raw_id in set(before_rows) | set(current_rows):
        if before_rows.get(raw_id) == current_rows.get(raw_id):
            continue
        if raw_id in before_rows and raw_id not in current_rows:
            raise ValueError(
                "Canonical BPMN definition deletion is not supported by Goal completion."
            )
        try:
            changed.add(UUID(str(raw_id)))
        except ValueError as error:
            raise ValueError("The Goal BPMN version scope contains an invalid definition ID.") from error

    before_nodes = before_sections.get("canvas_nodes", {})
    current_nodes = current_sections.get("canvas_nodes", {})
    before_edges = before_sections.get("canvas_edges", {})
    current_edges = current_sections.get("canvas_edges", {})
    if not all(isinstance(value, dict) for value in (
        before_nodes, current_nodes, before_edges, current_edges,
    )):
        raise ValueError("The Goal BPMN canvas scope is not a valid project snapshot.")

    definition_by_process_object: dict[str, UUID] = {}
    for raw_id, row in {**before_rows, **current_rows}.items():
        if not isinstance(row, dict):
            continue
        process_object_id = str(row.get("process_model_object_id") or "").strip()
        if process_object_id:
            try:
                definition_by_process_object[process_object_id] = UUID(str(raw_id))
            except ValueError as error:
                raise ValueError("The Goal BPMN version scope contains an invalid definition ID.") from error

    node_versions: dict[str, list[dict[str, Any]]] = {}
    process_object_by_container: dict[str, str] = {}
    for rows in (before_nodes, current_nodes):
        for raw_id, row in rows.items():
            if not isinstance(row, dict):
                continue
            node_versions.setdefault(str(raw_id), []).append(row)
            if str(row.get("node_type") or "") == "bpmnContainer":
                process_object_id = str(row.get("model_object_id") or "").strip()
                if process_object_id:
                    process_object_by_container[str(raw_id)] = process_object_id

    def is_bpmn_node(row: dict[str, Any]) -> bool:
        payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
        return str(row.get("node_type") or "").startswith("bpmn") or bool(
            payload.get("bpmn_semantic_key") or payload.get("bpmn_process_container_id")
        )

    def definition_for_node(row: dict[str, Any]) -> UUID | None:
        payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
        container_id = str(payload.get("bpmn_process_container_id") or "").strip()
        if not container_id and str(row.get("node_type") or "") == "bpmnContainer":
            container_id = str(row.get("id") or "").strip()
        process_object_id = process_object_by_container.get(container_id, "")
        return definition_by_process_object.get(process_object_id)

    changed_node_ids = {
        str(raw_id)
        for raw_id in set(before_nodes) | set(current_nodes)
        if before_nodes.get(raw_id) != current_nodes.get(raw_id)
    }
    for node_id in changed_node_ids:
        bpmn_rows = [row for row in node_versions.get(node_id, []) if is_bpmn_node(row)]
        for row in bpmn_rows:
            definition_id = definition_for_node(row)
            if definition_id is None:
                raise ValueError("A changed BPMN canvas element is not mapped to a canonical definition.")
            changed.add(definition_id)

    def is_bpmn_edge(row: dict[str, Any]) -> bool:
        style = row.get("style") if isinstance(row.get("style"), dict) else {}
        return bool(
            style.get("bpmnFlow")
            or style.get("bpmnFlowKind")
            or style.get("bpmn_semantic_key")
        )

    changed_edge_ids = {
        str(raw_id)
        for raw_id in set(before_edges) | set(current_edges)
        if before_edges.get(raw_id) != current_edges.get(raw_id)
    }
    for edge_id in changed_edge_ids:
        edge_rows = [
            row for row in (before_edges.get(edge_id), current_edges.get(edge_id))
            if isinstance(row, dict) and is_bpmn_edge(row)
        ]
        for row in edge_rows:
            mapped: set[UUID] = set()
            for endpoint in (row.get("source_node_id"), row.get("target_node_id")):
                for node in node_versions.get(str(endpoint), []):
                    if is_bpmn_node(node):
                        definition_id = definition_for_node(node)
                        if definition_id is not None:
                            mapped.add(definition_id)
            if not mapped:
                raise ValueError("A changed BPMN canvas connection is not mapped to a canonical definition.")
            changed.update(mapped)
    return changed


async def _server_bpmn_goal_completion_scope(
    session: AsyncSession,
    goal: AIGoal,
    *,
    current_version_id: UUID,
    evidenced_definition_ids: set[UUID],
) -> set[UUID]:
    """Union provider evidence with every BPMN definition changed by the Goal."""
    before_version = await session.get(ProjectVersion, goal.pre_goal_version_id)
    current_version = await session.get(ProjectVersion, current_version_id)
    if before_version is None or current_version is None:
        raise ValueError("The Goal BPMN version scope could not be reconstructed.")
    before_state = await reconstruct_version_state(session, before_version)
    current_state = await reconstruct_version_state(session, current_version)
    return set(evidenced_definition_ids) | _changed_bpmn_definition_ids(
        before_state,
        current_state,
    )


def _pause_for_bpmn_completion_gate(
    session: AsyncSession,
    goal: AIGoal,
    *,
    blocker_codes: list[str],
    details: dict[str, Any],
) -> None:
    codes = blocker_codes or ["bpmn_completion_gate_failed"]
    goal.status = "paused"
    goal.pause_reason = (
        "BPMN Goal completion is blocked by the canonical current-version validation gate: "
        + ", ".join(codes)
    )[:2000]
    add_goal_event(session, goal, "goal.paused", message=goal.pause_reason, data={
        "reason": "bpmn_completion_gate",
        "blocker_codes": codes,
        "details": details,
    })


class _BpmnFinalVersionGateBlocked(RuntimeError):
    def __init__(self, blocker_codes: list[str], details: dict[str, Any]) -> None:
        super().__init__(", ".join(blocker_codes))
        self.blocker_codes = blocker_codes
        self.details = details


async def _evidence_matches_current_state(
    session: AsyncSession,
    goal: AIGoal,
    evidence: list[dict[str, str]],
) -> bool:
    if not evidence:
        return False
    version = await session.get(ProjectVersion, goal.last_project_version_id)
    if not version:
        return False
    state = await reconstruct_version_state(session, version)
    allowed = {f"project:{goal.project_id}", f"version:{version.id}"}
    aliases = {
        "boards": "board",
        "model_objects": "model_object",
        "project_documents": "document",
        "canvas_nodes": "canvas_node",
        "canvas_edges": "canvas_edge",
        "bpmn_definitions": "bpmn_definition",
        "tasks": "task",
        "timelines": "timeline",
    }
    for section, prefix in aliases.items():
        allowed.update(f"{prefix}:{item_id}" for item_id in state.get("sections", {}).get(section, {}))
    return all(item["project_state_ref"] in allowed for item in evidence)


async def _finish_goal_without_mutation(
    session: AsyncSession,
    goal: AIGoal,
    run: AgentRun,
    result: dict[str, Any],
) -> None:
    goal_status = str(result.get("goal_status") or "in_progress")
    evidence = _normalized_goal_evidence(result.get("evidence"))
    goal.latest_evidence = evidence
    run.status = "completed"
    run.progress = 100
    run.finished_at = utc_now()
    await release_agent_run_credits(session, run, "Goal turn completed without a mutation")
    if goal_status == "objective_met" and await _evidence_matches_current_state(session, goal, evidence):
        validated_source_version_id = goal.last_project_version_id
        provider_bpmn_required, evidenced_bpmn_definition_ids = _bpmn_goal_completion_scope(
            run,
            result,
            evidence,
        )
        # Always derive the BPMN write set on objective_met. A provider cannot
        # bypass the canonical gate by omitting BPMN from routing or evidence.
        try:
            bpmn_definition_ids = await _server_bpmn_goal_completion_scope(
                session,
                goal,
                current_version_id=validated_source_version_id,
                evidenced_definition_ids=evidenced_bpmn_definition_ids,
            )
        except (KeyError, TypeError, ValueError) as error:
            scope_code = (
                "bpmn_definition_deletion_not_supported"
                if "definition deletion is not supported" in str(error).lower()
                else "bpmn_goal_version_scope_invalid"
            )
            _pause_for_bpmn_completion_gate(
                session,
                goal,
                blocker_codes=[scope_code],
                details={"error": str(error)[:1000]},
            )
            return
        bpmn_required = provider_bpmn_required or bool(bpmn_definition_ids)
        if bpmn_required:
            gate = await evaluate_bpmn_goal_completion_gate(
                session,
                project_id=goal.project_id,
                current_version_id=validated_source_version_id,
                affected_definition_ids=bpmn_definition_ids,
            )
            if not gate.allowed:
                _pause_for_bpmn_completion_gate(
                    session,
                    goal,
                    blocker_codes=gate.blocker_codes,
                    details=gate.details,
                )
                return
        creator = await session.get(User, goal.created_by_id)
        if not creator:
            goal.status = "failed"
            goal.active_slot = None
            goal.pause_reason = "The Goal creator no longer exists."
            return
        try:
            async with session.begin_nested():
                final = await create_project_version(
                    session,
                    goal.project_id,
                    creator,
                    f"Goal complete: {goal.objective[:150]}",
                    commit=False,
                )
                final.goal_id = goal.id
                final.ai_provenance = goal_provenance(
                    goal,
                    "final",
                    agent_run_id=str(run.id),
                    evidence=evidence,
                )
                definitions = list(await session.scalars(select(BpmnDefinition).where(
                    BpmnDefinition.project_id == goal.project_id,
                    BpmnDefinition.validated_version_id == validated_source_version_id,
                ).with_for_update())) if validated_source_version_id else []
                for definition in definitions:
                    definition.validated_version_id = final.id
                await session.flush()
                if bpmn_required:
                    final_gate = await evaluate_bpmn_goal_completion_gate(
                        session,
                        project_id=goal.project_id,
                        current_version_id=final.id,
                        affected_definition_ids=bpmn_definition_ids,
                    )
                    if not final_gate.allowed:
                        raise _BpmnFinalVersionGateBlocked(
                            final_gate.blocker_codes,
                            final_gate.details,
                        )
                goal.final_version_id = final.id
                goal.last_project_version_id = final.id
                goal.status = "awaiting_review"
                goal.pause_reason = ""
                add_goal_event(session, goal, "goal.awaiting_review", message="Goal completion is awaiting lead review", data={
                    "final_version_id": str(final.id), "evidence": evidence,
                })
                record_project_event(
                    session,
                    project_id=goal.project_id,
                    actor_id=goal.created_by_id,
                    event_type="ai_goal.awaiting_review",
                    entity_type="ai_goal",
                    entity_id=goal.id,
                    source="agent",
                    data={"final_version_id": str(final.id), "evidence": evidence},
                )
        except _BpmnFinalVersionGateBlocked as error:
            _pause_for_bpmn_completion_gate(
                session,
                goal,
                blocker_codes=error.blocker_codes,
                details=error.details,
            )
            return
    elif goal_status == "failed":
        goal.status = "failed"
        goal.active_slot = None
        goal.pause_reason = str(result.get("summary") or "Goal execution failed.")[:2000]
        add_goal_event(session, goal, "goal.failed", message=goal.pause_reason)
    elif (
        goal_status == "in_progress"
        and result.get("meaningful_progress") is True
        and goal.no_progress_count < 1
    ):
        goal.no_progress_count += 1
        goal.pause_reason = ""
        add_goal_event(session, goal, "goal.progress_reported", message=(
            str(result.get("summary") or "The Goal reported meaningful progress without a project mutation.")[:2000]
        ), data={"next_action": str(result.get("next_action") or "")[:2000]})
        try:
            async with session.begin_nested():
                await _queue_goal_run(
                    session,
                    goal,
                    reason="Continue once after meaningful non-mutating progress; produce evidence or a bounded mutation",
                )
        except HTTPException as error:
            detail = error.detail if isinstance(error.detail, dict) else {}
            goal.status = "budget_limited"
            goal.pause_reason = str(detail.get("message") or error.detail)
            add_goal_event(session, goal, "goal.budget_limited", message=goal.pause_reason)
    else:
        goal.status = "paused"
        goal.no_progress_count += 1
        goal.pause_reason = (
            "The completion claim lacked current project-state evidence."
            if goal_status == "objective_met"
            else str(
                result.get("next_action")
                or (
                    "The Goal stopped after repeated non-mutating progress to prevent an autonomous loop."
                    if goal.no_progress_count > 1
                    else "The Goal made no supported project change and needs input before continuing."
                )
            )[:2000]
        )
        add_goal_event(session, goal, "goal.paused", message=goal.pause_reason, data={
            "reason": "invalid_completion_evidence" if goal_status == "objective_met" else "no_mutation",
        })


async def process_goal_worker_completion(
    session: AsyncSession,
    run: AgentRun,
    payload: Any,
) -> None:
    goal = await session.scalar(select(AIGoal).where(AIGoal.id == run.goal_id).with_for_update())
    if not goal:
        run.status = "failed"
        run.error = "The durable Goal state is missing."
        run.finished_at = utc_now()
        await release_agent_run_credits(session, run, run.error)
        return
    goal.credits_consumed = await goal_credits_consumed(session, goal.id)
    if payload.outcome == "failed":
        usage = (await agent_run_usage_totals(session, [run.id])).get(run.id, {})
        if goal.status != "active":
            run.status = "failed"
            run.finished_at = utc_now()
            await release_agent_run_credits(session, run, "Goal provider failure reached an inactive safe boundary")
            add_goal_run_event(
                session,
                run,
                "agent_run.failed",
                message=run.error or "Goal provider attempt failed after the Goal stopped",
            )
            return
        blocker = await _goal_blocker(session, goal)
        if blocker:
            run.status = "failed"
            run.finished_at = utc_now()
            await release_agent_run_credits(session, run, "Goal permission, provider, or policy changed")
            goal.status = "paused"
            goal.pause_reason = blocker
            add_goal_run_event(session, run, "agent_run.failed", message=blocker)
            add_goal_event(session, goal, "goal.paused", message=blocker, data={"reason": "policy"})
            return
        remaining = max(0, goal.effective_credit_cap - goal.credits_consumed)
        if remaining <= 0:
            reason = "The Goal reached its total credit cap after billed provider usage."
            run.status = "failed"
            run.finished_at = utc_now()
            await release_agent_run_credits(session, run, reason)
            goal.status = "budget_limited"
            goal.pause_reason = reason
            add_goal_run_event(session, run, "agent_run.failed", message=run.error or reason)
            add_goal_event(session, goal, "goal.budget_limited", message=reason)
            return
        if run.attempt < run.max_attempts and usage.get("credits_reserved", 0) > 0:
            run.credit_budget = min(run.credit_budget, remaining)
            run.status = "queued"
            run.worker_id = ""
            add_goal_run_event(
                session,
                run,
                "agent_run.requeued",
                message=run.error or "Goal provider attempt failed",
                data={"remaining_goal_credit_cap": remaining, "credit_budget": run.credit_budget},
            )
            return
        run.status = "failed"
        run.finished_at = utc_now()
        await release_agent_run_credits(session, run, "Goal run failed")
        goal.status = "failed"
        goal.active_slot = None
        goal.pause_reason = run.error or "Goal provider attempt failed"
        add_goal_event(session, goal, "goal.failed", message=goal.pause_reason)
        return

    if goal.status != "active":
        run.status = "completed"
        run.progress = 100
        run.finished_at = utc_now()
        await release_agent_run_credits(session, run, "Goal result reached a paused safe boundary")
        add_goal_event(session, goal, "goal.result_suppressed", message="Goal result was not applied because the Goal is not active")
        return
    blocker = await _goal_blocker(session, goal)
    if blocker:
        goal.status = "paused"
        goal.pause_reason = blocker
        run.status = "completed"
        run.progress = 100
        run.finished_at = utc_now()
        await release_agent_run_credits(session, run, "Goal permission or policy changed")
        add_goal_event(session, goal, "goal.paused", message=blocker, data={"reason": "policy"})
        return
    if not await _project_matches_goal_version(session, goal):
        goal.status = "paused"
        goal.pause_reason = "The project changed while this Goal turn was running."
        run.status = "completed"
        run.progress = 100
        run.finished_at = utc_now()
        await release_agent_run_credits(session, run, "Goal project conflict")
        add_goal_event(session, goal, "goal.paused", message=goal.pause_reason, data={"reason": "project_conflict"})
        return

    result = payload.result if isinstance(payload.result, dict) else {}
    worker_change_set = normalize_worker_change_set(payload)
    if not worker_change_set:
        await _finish_goal_without_mutation(session, goal, run, result)
        return
    if str(result.get("goal_status") or "") == "objective_met":
        reason = "The Goal returned an invalid completion claim with an outstanding mutation."
        goal.status = "paused"
        goal.pause_reason = reason
        run.status = "failed"
        run.error = reason
        run.finished_at = utc_now()
        await release_agent_run_credits(session, run, reason)
        add_goal_event(session, goal, "goal.paused", message=reason, data={
            "reason": "invalid_worker_result",
            "agent_run_id": str(run.id),
            "operations": [item.operation for item in worker_change_set.operations],
        })
        return
    proposal = await create_worker_change_proposal(
        session,
        run,
        worker_change_set,
        decision_by_id=goal.created_by_id,
        decision_comment="Automatically applied by active Goal",
        goal_id=goal.id,
        goal_step=run.goal_step,
        decided_at=utc_now(),
    )
    run.status = "running"
    await release_agent_run_credits(session, run, "Goal provider turn completed; applying bounded mutation")
    project = await session.scalar(
        select(Project)
        .where(Project.id == goal.project_id, Project.deleted_at.is_(None))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if project is None:
        raise HTTPException(status_code=409, detail="The Goal project disappeared before mutation")
    boundary_reason = await _goal_blocker(session, goal) or ""
    boundary_status = "paused"
    if goal.status != "active":
        boundary_reason = "The Goal was paused before its mutation could be applied."
    if not boundary_reason and not await _project_matches_goal_version(session, goal):
        boundary_reason = "The project changed before the Goal mutation boundary."
    consumed = await goal_credits_consumed(session, goal.id)
    goal.credits_consumed = consumed
    if not boundary_reason and consumed > goal.effective_credit_cap:
        boundary_reason = "The Goal exceeded its effective total credit cap before mutation."
        boundary_status = "budget_limited"
    if boundary_reason:
        proposal.status = "failed"
        proposal.result = {"error": boundary_reason, "suppressed_at_boundary": True}
        await mark_change_set_failed(session, proposal, boundary_reason)
        run.status = "completed"
        run.progress = 100
        run.error = boundary_reason
        run.finished_at = utc_now()
        goal.status = boundary_status
        goal.pause_reason = boundary_reason
        add_goal_event(session, goal, f"goal.{boundary_status}", message=boundary_reason, data={
            "reason": "mutation_boundary",
            "proposal_id": str(proposal.id),
        })
        return
    creator = await session.get(User, goal.created_by_id)
    if not creator:
        raise HTTPException(status_code=409, detail="The Goal creator disappeared before its mutation boundary")
    try:
        async with session.begin_nested():
            project_sequence = await next_project_sequence(session, goal.project_id)
            mutation = await apply_project_change_set_in_session(
                session,
                proposal,
                project_sequence=project_sequence,
            )
            applied = await create_project_version(
                session,
                goal.project_id,
                creator,
                f"Goal step {run.goal_step}: {proposal.summary[:150]}",
                commit=False,
            )
            applied.goal_id = goal.id
            applied.ai_provenance = goal_provenance(
                goal,
                "step",
                goal_step=run.goal_step,
                agent_run_id=str(run.id),
                proposal_id=str(proposal.id),
            )
            await bind_bpmn_validation_to_version(
                session,
                mutation,
                project_id=goal.project_id,
                version_id=applied.id,
            )
    except (HTTPException, TypeError, ValueError) as error:
        detail = error.detail if isinstance(error, HTTPException) else str(error)
        message = str(detail)
        if proposal:
            proposal.status = "failed"
            proposal.result = {"error": message}
            await mark_change_set_failed(session, proposal, message)
        run.status = "failed"
        run.error = message
        run.finished_at = utc_now()
        goal.status = "paused"
        goal.pause_reason = message
        add_goal_event(session, goal, "goal.paused", message=message, data={
            "reason": "mutation_failed",
            "proposal_id": str(proposal.id),
        })
        return
    proposal.status = "applied"
    proposal.result = {"mutation": mutation, "applied_version_id": str(applied.id)}
    run.status = "completed"
    run.progress = 100
    run.finished_at = utc_now()
    run.result = {
        **result,
        "proposal_id": str(proposal.id),
        "applied_version_id": str(applied.id),
        "project_sequence": project_sequence,
        "target_board_id": str((mutation.get("resolvedReferences") or {}).get("new_board") or (run.checkpoint or {}).get("target_board_id") or "") or None,
    }
    goal.step_count += 1
    goal.last_project_version_id = applied.id
    goal.latest_evidence = _normalized_goal_evidence(result.get("evidence"))
    goal.no_progress_count = 0
    add_goal_event(session, goal, "goal.step_applied", message=proposal.summary, data={
        "goal_step": run.goal_step,
        "agent_run_id": str(run.id),
        "proposal_id": str(proposal.id),
        "version_id": str(applied.id),
    })
    record_project_event(
        session,
        project_id=goal.project_id,
        actor_id=goal.created_by_id,
        event_type="ai_goal.step_applied",
        entity_type="ai_goal",
        entity_id=goal.id,
        source="agent",
        request_id=proposal.idempotency_key,
        data={
            "goal_step": run.goal_step,
            "agent_run_id": str(run.id),
            "proposal_id": str(proposal.id),
            "version_id": str(applied.id),
            "operation": proposal.operation,
            "domains": proposal.domains,
        },
    )
    try:
        async with session.begin_nested():
            await _queue_goal_run(session, goal, reason="Verify the applied step and continue toward the objective")
    except HTTPException as error:
        detail = error.detail if isinstance(error.detail, dict) else {}
        goal.status = "budget_limited"
        goal.pause_reason = str(detail.get("message") or error.detail)
        add_goal_event(session, goal, "goal.budget_limited", message=goal.pause_reason)


async def prepare_goal_run_for_lease(session: AsyncSession, run: AgentRun) -> bool:
    if not run.goal_id:
        return True
    goal = await session.scalar(select(AIGoal).where(AIGoal.id == run.goal_id).with_for_update())
    if not goal or goal.status != "active" or goal.last_run_id != run.id:
        run.status = "cancelled"
        run.finished_at = utc_now()
        await release_agent_run_credits(session, run, "Goal is no longer active at lease boundary")
        return False
    blocker = await _goal_blocker(session, goal)
    if blocker or not await _project_matches_goal_version(session, goal):
        goal.status = "paused"
        goal.pause_reason = blocker or "The project changed before the Goal turn was leased."
        run.status = "cancelled"
        run.finished_at = utc_now()
        await release_agent_run_credits(session, run, goal.pause_reason)
        add_goal_event(session, goal, "goal.paused", message=goal.pause_reason)
        return False
    consumed = await goal_credits_consumed(session, goal.id)
    goal.credits_consumed = consumed
    if consumed >= goal.effective_credit_cap:
        goal.status = "budget_limited"
        goal.pause_reason = "The Goal reached its total credit cap."
        run.status = "cancelled"
        run.finished_at = utc_now()
        await release_agent_run_credits(session, run, goal.pause_reason)
        add_goal_event(session, goal, "goal.budget_limited", message=goal.pause_reason)
        return False
    return True


async def recover_stale_goal_applications(session: AsyncSession, *, now: datetime) -> int:
    """Turn abandoned post-provider apply checkpoints into an explicit safe pause."""
    cutoff = now - timedelta(minutes=5)
    rows = (await session.execute(
        select(AgentRun, ProjectChangeProposal)
        .join(ProjectChangeProposal, ProjectChangeProposal.agent_run_id == AgentRun.id)
        .where(
            AgentRun.goal_id.is_not(None),
            AgentRun.status == "running",
            AgentRun.lease_token_hash.is_(None),
            AgentRun.updated_at <= cutoff,
            ProjectChangeProposal.status == "applying",
        )
        .with_for_update(skip_locked=True)
    )).all()
    recovered = 0
    for run, proposal in rows:
        goal = await session.scalar(select(AIGoal).where(
            AIGoal.id == run.goal_id,
        ).with_for_update())
        reason = "A Goal mutation checkpoint was interrupted. Review project state before resuming."
        proposal.status = "failed"
        proposal.result = {"error": reason, "recovered_stale_apply": True}
        await mark_change_set_failed(session, proposal, reason)
        run.status = "failed"
        run.error = reason
        run.finished_at = now
        if goal and goal.status == "active":
            goal.status = "paused"
            goal.pause_reason = reason
            add_goal_event(session, goal, "goal.paused", message=reason, data={
                "reason": "stale_mutation_checkpoint",
                "agent_run_id": str(run.id),
                "proposal_id": str(proposal.id),
            })
        recovered += 1
    return recovered


async def fail_goal_after_terminal_run(session: AsyncSession, run: AgentRun, *, reason: str) -> None:
    if not run.goal_id:
        return
    goal = await session.scalar(select(AIGoal).where(
        AIGoal.id == run.goal_id,
    ).with_for_update())
    if not goal or goal.status != "active" or goal.last_run_id != run.id:
        return
    goal.status = "failed"
    goal.active_slot = None
    goal.pause_reason = reason
    add_goal_event(session, goal, "goal.failed", message=reason, data={
        "agent_run_id": str(run.id),
        "reason": "terminal_run_failure",
    })


@router.post("/{project_id}/ai/conversations/{conversation_id}/goals", status_code=201)
async def start_goal(
    project_id: UUID,
    conversation_id: UUID,
    payload: AIGoalCreate,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    conversation = await session.scalar(select(AIConversation).where(
        AIConversation.id == conversation_id,
        AIConversation.project_id == project_id,
        AIConversation.created_by_id == user.id,
        AIConversation.archived_at.is_(None),
    ))
    if not conversation:
        raise HTTPException(status_code=404, detail="AI conversation not found")
    from ..ai_orchestration.board_targeting import resolve_board_target
    from .ai_chat import recent_provenance_board, validate_board

    previous_board = await session.scalar(select(Board).where(
        Board.id == conversation.active_board_id,
        Board.project_id == project_id,
        Board.deleted_at.is_(None),
    )) if conversation.active_board_id else None
    viewed_board_id = payload.active_board_id if "active_board_id" in payload.model_fields_set else conversation.active_board_id
    viewed_board = await validate_board(session, project_id, viewed_board_id)
    boards = list(await session.scalars(select(Board).where(
        Board.project_id == project_id,
        Board.deleted_at.is_(None),
    ).order_by(Board.updated_at.desc(), Board.id)))
    provenance_board = await recent_provenance_board(session, project_id, conversation.id)
    target = resolve_board_target(
        payload.objective,
        current_board={"id": str(viewed_board.id), "name": viewed_board.name} if viewed_board else None,
        previous_board={"id": str(previous_board.id), "name": previous_board.name} if previous_board else None,
        boards=[{"id": str(board.id), "name": board.name, "revision": board.revision} for board in boards],
        provenance_board={"id": str(provenance_board.id), "name": provenance_board.name} if provenance_board else None,
        has_current_selection=False,
    )
    conversation.active_board_id = viewed_board.id if viewed_board else None
    conversation.context = {
        **(conversation.context if isinstance(conversation.context, dict) else {}),
        "board_id": str(viewed_board.id) if viewed_board else None,
        "board_name": viewed_board.name if viewed_board else "",
        "board_target": target.to_dict(),
    }
    try:
        goal = await start_goal_for_conversation(
            session,
            project_id,
            conversation,
            user,
            objective=payload.objective,
            user_credit_cap=payload.user_credit_cap,
            reasoning_effort=payload.reasoning_effort,
        )
        await session.commit()
    except IntegrityError as error:
        await session.rollback()
        raise HTTPException(status_code=409, detail={"code": "active_goal_exists"}) from error
    await session.refresh(goal)
    return await goal_view(session, goal, include_events=True)


@router.get("/{project_id}/ai/goals/{goal_id}")
async def get_goal(
    project_id: UUID,
    goal_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    goal, _role = await _owned_goal(session, project_id, goal_id, user)
    return await goal_view(session, goal, include_events=True)


@router.post("/{project_id}/ai/goals/{goal_id}/pause")
async def pause_goal(
    project_id: UUID,
    goal_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    goal, _role = await _owned_goal(session, project_id, goal_id, user, lock=True)
    if goal.status == "active":
        goal.status = "paused"
        goal.pause_reason = "Paused by a user."
        await _cancel_queued_goal_runs(session, goal, reason=goal.pause_reason)
        add_goal_event(session, goal, "goal.paused", actor_id=user.id, message=goal.pause_reason, data={"reason": "user"})
        await session.commit()
    return await goal_view(session, goal, include_events=True)


@router.post("/{project_id}/ai/goals/{goal_id}/resume")
async def resume_goal(
    project_id: UUID,
    goal_id: UUID,
    payload: AIGoalResume,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    goal, _role = await _owned_goal(session, project_id, goal_id, user, lock=True)
    if goal.status not in {"paused", "budget_limited"}:
        raise HTTPException(status_code=409, detail="Only a paused or budget-limited Goal can be resumed")
    in_flight = await session.scalar(select(AgentRun.id).where(
        AgentRun.goal_id == goal.id,
        AgentRun.status.in_(("leased", "running")),
    ).limit(1))
    if in_flight:
        raise HTTPException(status_code=409, detail="Wait for the current Goal turn to reach a safe boundary")
    policy = await _effective_goal_policy(session, goal, project_id)
    if payload.user_credit_cap is not None:
        if payload.user_credit_cap > policy["max_credit_budget"]:
            raise HTTPException(status_code=422, detail=f"Goal credit cap exceeds the effective maximum of {policy['max_credit_budget']}")
        if goal.user_credit_cap is not None and payload.user_credit_cap < goal.user_credit_cap:
            raise HTTPException(status_code=422, detail="A resumed Goal credit cap may only be increased")
        goal.user_credit_cap = payload.user_credit_cap
        goal.effective_credit_cap = min(policy["max_credit_budget"], payload.user_credit_cap)
    consumed = await goal_credits_consumed(session, goal.id)
    if consumed >= goal.effective_credit_cap:
        raise HTTPException(status_code=409, detail="Increase the Goal credit cap before resuming")
    resume_feedback = goal.pause_reason.strip()
    goal.status = "active"
    goal.pause_reason = ""
    if goal.final_version_id:
        goal.final_version_id = None
        goal.review_id = None
    add_goal_event(session, goal, "goal.resumed", actor_id=user.id, message="Goal resumed", data={
        "effective_credit_cap": goal.effective_credit_cap,
    })
    await _queue_goal_run(session, goal, reason=(
        "Resume after user review or feedback"
        + (f". Feedback to address: {resume_feedback[:4000]}" if resume_feedback else "")
    ))
    await session.commit()
    await session.refresh(goal)
    return await goal_view(session, goal, include_events=True)


@router.post("/{project_id}/ai/goals/{goal_id}/cancel")
async def cancel_goal(
    project_id: UUID,
    goal_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    goal, _role = await _owned_goal(session, project_id, goal_id, user, lock=True)
    if goal.status not in {"completed", "cancelled", "undone"}:
        goal.status = "cancelled"
        goal.active_slot = None
        goal.cancelled_at = utc_now()
        goal.pause_reason = "Cancelled by a user."
        await _cancel_queued_goal_runs(session, goal, reason=goal.pause_reason)
        add_goal_event(session, goal, "goal.cancelled", actor_id=user.id, message=goal.pause_reason)
        record_project_event(
            session,
            project_id=project_id,
            actor_id=user.id,
            event_type="ai_goal.cancelled",
            entity_type="ai_goal",
            entity_id=goal.id,
            source="user",
        )
        await session.commit()
    return await goal_view(session, goal, include_events=True)


@router.post("/{project_id}/ai/goals/{goal_id}/undo")
async def undo_goal(
    project_id: UUID,
    goal_id: UUID,
    payload: AIGoalUndo,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    goal, role = await _owned_goal(session, project_id, goal_id, user, lock=True)
    if goal.status == "undone":
        return await goal_view(session, goal, include_events=True)
    if goal.created_by_id != user.id and role not in MANAGE_GOAL_ROLES:
        raise HTTPException(status_code=403, detail="Only the Goal creator or a project administrator can undo it")
    other_active = await session.scalar(select(AIGoal.id).where(
        AIGoal.project_id == project_id,
        AIGoal.active_slot.is_(True),
        AIGoal.id != goal.id,
    ).limit(1))
    if other_active:
        raise HTTPException(status_code=409, detail="Cancel the newer active Goal before undoing this Goal")
    intervening = await goal_has_intervening_changes(session, goal)
    if intervening and not payload.acknowledge_intervening_changes:
        raise HTTPException(status_code=409, detail={
            "code": "goal_undo_intervening_changes",
            "message": "Newer project changes will be overwritten. Review the diff and confirm again.",
            "requires_confirmation": True,
            "compare_from_version_id": str(goal.pre_goal_version_id),
            "compare_to_version_id": str(goal.final_version_id or goal.last_project_version_id),
        })
    runs = list(await session.scalars(select(AgentRun).where(
        AgentRun.goal_id == goal.id,
        AgentRun.status.in_(ACTIVE_GOAL_RUN_STATUSES),
    ).with_for_update()))
    for run in runs:
        run.status = "cancelled"
        run.finished_at = utc_now()
        run.lease_token_hash = None
        run.lease_expires_at = None
        await release_agent_run_credits(session, run, "Goal undone")
    target = await session.get(ProjectVersion, goal.pre_goal_version_id)
    if not target:
        raise HTTPException(status_code=409, detail="The pre-Goal version is unavailable")
    target_state = await reconstruct_version_state(session, target)
    safety = await create_project_version(
        session,
        project_id,
        user,
        f"Before undoing Goal: {goal.objective[:140]}",
        commit=False,
    )
    safety.goal_id = goal.id
    safety.ai_provenance = goal_provenance(goal, "undo_safety")
    await restore_project_state(session, project_id, target_state)
    restored = await create_project_version(
        session,
        project_id,
        user,
        f"Undid Goal: {goal.objective[:150]}",
        commit=False,
    )
    restored.goal_id = goal.id
    restored.ai_provenance = goal_provenance(
        goal,
        "undo",
        restored_version_id=str(target.id),
        safety_version_id=str(safety.id),
    )
    await bind_restored_bpmn_definitions_to_version(
        session,
        project_id=project_id,
        version_id=restored.id,
    )
    goal.status = "undone"
    goal.active_slot = None
    goal.undone_at = utc_now()
    goal.pause_reason = ""
    add_goal_event(session, goal, "goal.undone", actor_id=user.id, message="Goal changes were restored to the pre-Goal state", data={
        "pre_goal_version_id": str(target.id),
        "safety_version_id": str(safety.id),
        "restored_version_id": str(restored.id),
        "intervening_changes_acknowledged": intervening,
    })
    record_project_event(
        session,
        project_id=project_id,
        actor_id=user.id,
        event_type="ai_goal.undone",
        entity_type="ai_goal",
        entity_id=goal.id,
        source="user",
        data={
            "pre_goal_version_id": str(target.id),
            "safety_version_id": str(safety.id),
            "restored_version_id": str(restored.id),
            "intervening_changes_acknowledged": intervening,
        },
    )
    await session.commit()
    await session.refresh(goal)
    return await goal_view(session, goal, include_events=True)
