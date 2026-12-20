from __future__ import annotations

import json
import logging
import re
from typing import Any

import httpx

from .config import settings
from .schemas import SupportAssistantRequest, SupportTicketRefinementRequest

logger = logging.getLogger("costruct.support_assistant")
OPENAI_API_BASE = "https://api.openai.com/v1"
ANTHROPIC_API_BASE = "https://api.anthropic.com/v1"

PRODUCT_CONTEXT = """co:struct is an agentic operating-model workspace. It includes an infinite canvas,
timeline and BPMN planning, DBML/database diagrams, 3D camera views, project versions with review and
release governance, dossiers/documents, project roles, governed AI workflows, MCP access, billing,
social sign-in, and private human support cases. Canvas changes are saved automatically. Plan mode presents a
reviewable plan before handing accepted work to Agent mode. Agent applies bounded changes automatically with an
immutable version and guarded undo; Goal runs autonomously within its cap and ends in governed lead review.
MCP proposal-token writes remain inert until an authorised reviewer approves them. Platform administration is
restricted to platform administrators; ordinary project users cannot access it."""

PAGE_DOCUMENTATION: dict[str, str] = {
    "public_home": (
        "The public home explains co:struct's operating-model workspace, governed collaboration, "
        "and AI-assisted modelling. Visitors can explore product capabilities, open pricing, or sign in."
    ),
    "mission_control": (
        "The project index is the signed-in portfolio home. It presents each real project with a concise preview "
        "of its scheduled work, plus direct access to milestones and approvals. Users can open an existing workspace, "
        "create a project when entitled, switch organisation, manage their subscription, or open the account menu."
    ),
    "project_editor": (
        "The project editor is the working area for a project. Users can model on the canvas, work with timelines, "
        "BPMN and DBML, organise documents and dossiers, inspect or restore versions, request review and release, "
        "and use governed AI workflows or project-scoped MCP access according to their role."
    ),
    "pricing": (
        "The pricing page compares Free, Pro, Team, and Enterprise plans, billing cycles, included limits, and "
        "prepaid AI credit packs. Signed-in organisation owners can continue to subscription management."
    ),
    "admin": (
        "The platform administration page is restricted to platform administrators. It covers users, organisations, "
        "AI configuration and usage, support routing, privacy operations, billing diagnostics, audit, and health."
    ),
    "invitation": (
        "The invitation page previews a project invitation, helps the invited person authenticate with the intended "
        "email address, and lets them accept the project role before opening co:struct."
    ),
    "authentication": (
        "Authentication pages support email and password sign-in, registration, email verification, password reset, "
        "and configured social providers. Provider buttons only appear when their server credentials are configured."
    ),
    "legal": (
        "The legal pages contain co:struct's Terms, Privacy notice, and Cookies and storage notice. Privacy requests "
        "and personal-data exports are managed outside the support chat."
    ),
    "application": (
        "This co:struct application page is part of the signed-in product. Use the page's primary navigation to "
        "continue your current workflow, or ask a specific question about the control you are trying to use."
    ),
}

GUIDE_ANSWERS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("version", "restore", "release", "review"),
     "Open Versions from the project editor. You can save a labelled version, compare snapshots, request review, release an approved version, or restore it with explicit confirmation."),
    (("mcp", "token", "integration"),
     "Open AI workflows in the editor and use MCP access. Tokens are project-scoped, capability-limited, expire, and can be revoked; proposals still follow project governance."),
    (("agent", "ai", "workflow", "proposal"),
     "Open AI workflows inside the project editor. Runs are durable and budgeted, and any proposed model change must be reviewed before it is applied."),
    (("3d", "camera", "perspective"),
     "Use 3D and Camera in the lower-left canvas controls. Perspective geometry and depth sorting apply to canvas and DBML surfaces; pan and zoom continue to use the demand-driven renderer."),
    (("bpmn", "lane", "swimlane"),
     "BPMN lanes are structural containers: dragging a lane cannot overlap another lane, and resizing one shifts lower lanes while keeping its contained nodes aligned."),
    (("timeline", "task", "reorder", "gantt"),
     "In a timeline, drag a task vertically above or below another task to change its stack order. Dragging across lanes or containers also updates the task's structural placement."),
    (("database", "dbml", "table"),
     "Database and DBML diagrams use level-of-detail rendering: distant tables become lightweight proxies and detailed rows are drawn only when useful, so large schemas stay responsive."),
    (("login", "sign in", "google", "microsoft", "github"),
     "Use Log in for email/password or a configured Google, Microsoft, or GitHub provider. A social provider is disabled until its server-side OAuth credentials are configured."),
    (("pricing", "plan", "billing"),
     "Visit /pricing for the original Free, Pro, Team, and Enterprise catalogue. AI credit is prepaid separately in $5, $10, $25, and $50 packs. Organisation billing and entitlements control access; the pricing page itself does not grant features."),
    (("admin", "super admin", "platform"),
     "The platform admin console is available at /admin only to users explicitly marked as platform administrators. Project roles do not grant platform administration."),
    (("document", "dossier", "docs"),
     "Open Docs in the project editor to create and manage project documentation and dossiers alongside the model and its governed versions."),
)


def vague_support_question(message: str) -> bool:
    words = re.findall(r"[a-z0-9]+", message.casefold())
    normalized = " ".join(words)
    return len(words) <= 2 or normalized in {
        "can you help",
        "can you help me",
        "help me please",
        "i need help",
        "it does not work",
        "its not working",
        "what do i do",
    }


def page_documentation(page_context: dict[str, str] | None = None) -> str:
    context = page_context or {}
    path = context.get("path", "").split("?", 1)[0].rstrip("/") or "/"
    if path == "/projects":
        key = "mission_control"
    elif re.fullmatch(r"/projects/[^/]+/boards/[^/]+", path):
        key = "project_editor"
    elif path == "/pricing":
        key = "pricing"
    elif path == "/admin":
        key = "admin"
    elif path == "/invitation":
        key = "invitation"
    elif path in {"/login", "/register", "/forgot-password", "/reset-password", "/verify-email", "/auth/social/complete"}:
        key = "authentication"
    elif path.startswith("/legal/"):
        key = "legal"
    elif path == "/":
        key = "public_home"
    else:
        key = context.get("surface", "application")
    return PAGE_DOCUMENTATION.get(key, PAGE_DOCUMENTATION["application"])


def guide_response(message: str, page_context: dict[str, str] | None = None) -> str:
    normalized_question = " ".join(re.findall(r"[a-z0-9]+", message.casefold()))
    if normalized_question in {
        "what can i do on this page",
        "what can i do here",
        "help me with this page",
        "how do i use this page",
    }:
        return page_documentation(page_context)
    if vague_support_question(message):
        return (
            "I can help, but I need a little more detail. What are you trying to do, and which part of "
            "co:struct are you using—for example the canvas, timeline, BPMN, DBML, versions, AI workflows, "
            "access, billing, or administration?"
        )

    lowered = message.casefold()
    best: tuple[int, str] | None = None
    for terms, answer in GUIDE_ANSWERS:
        score = sum(term in lowered for term in terms)
        if score and (best is None or score > best[0]):
            best = (score, answer)
    if best:
        return best[1]
    return (
        "I couldn't resolve that from the product guide. Tell me which co:struct area you are using and "
        "what you expected to happen, or escalate this conversation to a private support case."
    )


def _extract_text(body: dict[str, Any]) -> str:
    for item in body.get("output", []):
        if not isinstance(item, dict) or item.get("type") != "message":
            continue
        for content in item.get("content", []):
            if isinstance(content, dict) and content.get("type") == "output_text":
                text = str(content.get("text") or "").strip()
                if text:
                    return text
    return ""


def _extract_anthropic_text(body: dict[str, Any]) -> str:
    for item in body.get("content", []):
        if isinstance(item, dict) and item.get("type") == "text":
            text = str(item.get("text") or "").strip()
            if text:
                return text
    return ""


async def _provider_text(
    *,
    provider: str,
    api_key: str,
    model_name: str,
    system_prompt: str,
    messages: list[dict[str, str]],
    max_output_tokens: int,
    reasoning_effort: str | None,
) -> str:
    if provider == "openai":
        payload: dict[str, Any] = {
            "model": model_name,
            "store": False,
            "input": [{"role": "developer", "content": system_prompt}, *messages],
            "max_output_tokens": max_output_tokens,
        }
        if reasoning_effort:
            payload["reasoning"] = {"effort": reasoning_effort}
        async with httpx.AsyncClient(
            base_url=OPENAI_API_BASE,
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=min(settings.openai_request_timeout_seconds, 60),
        ) as client:
            response = await client.post("/responses", json=payload)
            response.raise_for_status()
            return _extract_text(response.json())
    if provider == "anthropic":
        payload = {
            "model": model_name,
            "system": system_prompt,
            "messages": messages,
            "max_tokens": max_output_tokens,
        }
        if reasoning_effort:
            payload["output_config"] = {"effort": reasoning_effort}
        async with httpx.AsyncClient(
            base_url=ANTHROPIC_API_BASE,
            headers={
                "x-api-key": api_key,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            },
            timeout=min(settings.anthropic_request_timeout_seconds, 60),
        ) as client:
            response = await client.post("/messages", json=payload)
            response.raise_for_status()
            return _extract_anthropic_text(response.json())
    raise ValueError("unsupported support provider")


GUIDED_MAX_TURNS = 5
TICKET_INTENT_OPENERS = {
    "help me raise a ticket",
    "i need help raising a ticket",
    "i would like to raise a ticket",
    "i'd like to raise a ticket",
    "raise a support ticket",
    "create a support case",
    "i need general support",
    "i would like to report a bug",
    "i'd like to report a bug",
    "i would like to request a feature",
    "i'd like to request a feature",
    "i need help with billing",
    "i would like to give feedback",
    "i'd like to give feedback",
}

GUIDED_TICKET_PROMPT = """You are co:struct's guided support-case assistant. Help the requester turn their issue into a clear private support case in no more than {max_turns} exchanges.

Ask exactly ONE short follow-up question at a time until you have:
- a clear subject;
- a detailed description of what they were doing and where;
- what happened and what they expected instead; and
- an appropriate priority.

Never ask for a name, email address, credentials, secrets, or information already present in the conversation. If the requester says cancel or never mind, output only {{"ready": false, "cancelled": true}}. When the case is clear, output only one JSON object with this shape:
{{"ready": true, "subject": "...", "priority": "normal", "description": "..."}}

Valid priority values are normal, high, and urgent. Otherwise reply in one or two short sentences ending with exactly one question. Do not claim a case has been created; creation happens only after the requester confirms the draft."""


def _bounded_page_context(values: dict[str, str]) -> dict[str, str]:
    return {key[:80]: value[:300] for key, value in values.items() if key and value}


def _conversation_with_current(payload: SupportTicketRefinementRequest) -> list[dict[str, str]]:
    messages = [
        {"role": item.role, "content": item.content[:2_000]}
        for item in payload.conversation_history[-(GUIDED_MAX_TURNS * 2):]
    ]
    current = payload.message.strip()[:2_000]
    if not messages or messages[-1]["role"] != "user" or messages[-1]["content"].strip() != current:
        messages.append({"role": "user", "content": current})
    total = 0
    bounded: list[dict[str, str]] = []
    for item in reversed(messages):
        remaining = 8_000 - total
        if remaining <= 0:
            break
        content = item["content"][-remaining:]
        bounded.append({"role": item["role"], "content": content})
        total += len(content)
    return list(reversed(bounded))


def _normalize_ticket_message(message: str) -> str:
    return " ".join(re.findall(r"[a-z0-9']+", message.casefold()))


def _ticket_detail_messages(messages: list[dict[str, str]]) -> list[str]:
    details: list[str] = []
    for item in messages:
        if item["role"] != "user":
            continue
        content = " ".join(item["content"].split()).strip()
        normalized = _normalize_ticket_message(content)
        if normalized in TICKET_INTENT_OPENERS or len(re.findall(r"[a-z0-9]+", normalized)) < 3:
            continue
        details.append(content)
    return details


def _priority_from_details(details: list[str]) -> str:
    text = " ".join(details).casefold()
    if any(term in text for term in ("security incident", "data loss", "production is down", "all users", "service outage")):
        return "urgent"
    if any(term in text for term in ("blocked", "blocks", "can't continue", "cannot continue", "deadline", "release failed")):
        return "high"
    return "normal"


def _draft_from_details(payload: SupportTicketRefinementRequest, details: list[str]) -> dict[str, str]:
    first_sentence = re.split(r"(?<=[.!?])\s+", details[0], maxsplit=1)[0]
    subject = first_sentence.strip(" .:-")[:200]
    if len(subject) < 3:
        subject = "Help with co:struct"
    context = _bounded_page_context(payload.page_context)
    description_lines = [
        f"Support area: {context.get('surface', 'application').replace('_', ' ')}",
        f"Page: {context.get('path', 'Not provided')}",
    ]
    if context.get("project_name"):
        description_lines.append(f"Project: {context['project_name']}")
    if context.get("project_id"):
        description_lines.append(f"Project ID: {context['project_id']}")
    description_lines.extend(["", "Requester details:", *[f"- {detail}" for detail in details]])
    return {
        "subject": subject,
        "priority": _priority_from_details(details),
        "description": "\n".join(description_lines)[:20_000],
    }


def _fallback_ticket_refinement(payload: SupportTicketRefinementRequest) -> dict[str, Any]:
    if re.search(r"\b(cancel|never mind|nevermind|stop)\b", payload.message.casefold()):
        return {
            "response": "No problem. The case draft was cancelled.",
            "mode": "product_guide",
            "ready": False,
            "ticket_data": None,
            "cancelled": True,
        }
    messages = _conversation_with_current(payload)
    details = _ticket_detail_messages(messages)
    if not details:
        response = "What were you trying to do, and which co:struct page or tool were you using?"
    else:
        combined = " ".join(details).casefold()
        if payload.intent in {"feature_request", "feedback"}:
            clear = len(re.findall(r"[a-z0-9]+", combined)) >= 12 or len(details) >= 2
            response = "What outcome would this change help you achieve?"
        else:
            has_observed = any(term in combined for term in (
                "error", "failed", "failure", "stuck", "loading", "nothing", "instead", "doesn't",
                "does not", "can't", "cannot", "missing", "wrong", "blocked", "unexpected",
            ))
            has_expected = any(term in combined for term in (
                "expect", "should", "wanted", "supposed", "trying to", "meant to",
            ))
            clear = has_observed and has_expected
            response = (
                "What happened instead, including any error or unexpected behaviour?"
                if not has_observed
                else "What did you expect to happen instead?"
            )
        if clear:
            return {
                "response": "I have enough detail to prepare the case. Review it, then choose Raise ticket.",
                "mode": "product_guide",
                "ready": True,
                "ticket_data": _draft_from_details(payload, details),
                "cancelled": False,
            }
    return {
        "response": response,
        "mode": "product_guide",
        "ready": False,
        "ticket_data": None,
        "cancelled": False,
    }


def _extract_ticket_json(text: str) -> tuple[dict[str, str] | None, bool]:
    candidates = [text]
    start, end = text.find("{"), text.rfind("}")
    if start >= 0 and end > start:
        candidates.append(text[start:end + 1])
    for candidate in candidates:
        try:
            data = json.loads(candidate)
        except (TypeError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        if data.get("cancelled") is True:
            return None, True
        if data.get("ready") is not True:
            continue
        subject = str(data.get("subject") or "").strip()[:200]
        description = str(data.get("description") or "").strip()[:20_000]
        priority = str(data.get("priority") or "normal").strip().casefold()
        if priority not in {"normal", "high", "urgent"}:
            priority = "normal"
        if len(subject) >= 3 and len(description) >= 10:
            return {"subject": subject, "description": description, "priority": priority}, False
    return None, False


async def refine_support_ticket(
    payload: SupportTicketRefinementRequest,
    *,
    model_name: str,
    provider_enabled: bool = True,
    provider: str = "openai",
    api_key: str = "",
    reasoning_effort: str | None = None,
) -> dict[str, Any]:
    fallback = _fallback_ticket_refinement(payload)
    if not provider_enabled or not api_key:
        return fallback

    messages = _conversation_with_current(payload)
    context = _bounded_page_context(payload.page_context)
    prompt = (
        GUIDED_TICKET_PROMPT.format(max_turns=GUIDED_MAX_TURNS)
        + f"\n\nTicket intent: {payload.intent.replace('_', ' ')}"
        + f"\nCurrent page context: {context}"
        + f"\nCurrent page documentation: {page_documentation(context)}"
    )
    try:
        text = await _provider_text(
            provider=provider,
            api_key=api_key,
            model_name=model_name,
            system_prompt=prompt,
            messages=messages,
            max_output_tokens=300,
            reasoning_effort=reasoning_effort,
        )
        if not text:
            raise ValueError("provider returned no response text")
        ticket_data, cancelled = _extract_ticket_json(text)
        if cancelled:
            return {
                "response": "No problem. The case draft was cancelled.",
                "mode": "ai",
                "ready": False,
                "ticket_data": None,
                "cancelled": True,
            }
        if ticket_data:
            return {
                "response": "I have enough detail to prepare the case. Review it, then choose Raise ticket.",
                "mode": "ai",
                "ready": True,
                "ticket_data": ticket_data,
                "cancelled": False,
            }
        return {
            "response": text[:4_000],
            "mode": "ai",
            "ready": False,
            "ticket_data": None,
            "cancelled": False,
        }
    except Exception as exc:
        logger.warning("Guided support ticket provider unavailable: %s", type(exc).__name__)
        return fallback


async def answer_support_question(
    payload: SupportAssistantRequest,
    *,
    model_name: str,
    provider_enabled: bool = True,
    provider: str = "openai",
    api_key: str = "",
    reasoning_effort: str | None = None,
) -> dict[str, Any]:
    fallback = guide_response(payload.message, payload.page_context)
    if not provider_enabled or not api_key:
        return {"response": fallback, "mode": "product_guide", "suggest_ticket": False}

    history = [
        {"role": item.role, "content": item.content}
        for item in payload.conversation_history[-10:]
    ]
    page_context = _bounded_page_context(payload.page_context)
    current_page_documentation = page_documentation(page_context)
    try:
        system_prompt = (
            "You are co:struct's support assistant. Answer only about the product using the "
            "authoritative context below. Be concise and never invent capabilities, credentials, "
            "customer data, or project changes. You cannot inspect or mutate the user's project. "
            "When a question is vague, underspecified, or could refer to multiple workflows, ask "
            "exactly one short clarifying question that helps the user refine it instead of guessing, "
            "and do not recommend escalation yet. Only after the user has clarified their question, "
            "if it still cannot be resolved from the context, explicitly recommend escalating to a "
            "private support case. Use the current page documentation when the requester asks what "
            "they can do on this page.\n\n" + PRODUCT_CONTEXT
            + "\n\nCurrent page documentation:\n" + current_page_documentation
        )
        text = await _provider_text(
            provider=provider,
            api_key=api_key,
            model_name=model_name,
            system_prompt=system_prompt,
            messages=[
                *history,
                {"role": "user", "content": f"Page context: {page_context}\n\nQuestion: {payload.message}"},
            ],
            max_output_tokens=500,
            reasoning_effort=reasoning_effort,
        )
        if not text:
            raise ValueError("provider returned no response text")
        ticket_terms = ("support case", "support ticket", "escalat", "contact support")
        return {
            "response": text[:4_000],
            "mode": "ai",
            "suggest_ticket": any(term in text.casefold() for term in ticket_terms),
        }
    except Exception as exc:
        logger.warning("Support assistant provider unavailable: %s", type(exc).__name__)
        return {"response": fallback, "mode": "product_guide", "suggest_ticket": True}
