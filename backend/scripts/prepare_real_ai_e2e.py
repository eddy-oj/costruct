"""Prepare a disposable, billable browser-acceptance project without logging secrets."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import urllib.error
import urllib.request
from decimal import Decimal
from pathlib import Path

from sqlalchemy import select

from app.billing_catalog_seed import (
    ensure_billing_catalog,
    ensure_openai_provider_configuration,
    ensure_platform_ai_configuration,
)
from app.config import settings
from app.database import SessionLocal
from app.models import (
    AIOrchestrationOverride,
    Board,
    CreditBalance,
    Organization,
    Project,
    ProjectAIConfiguration,
    User,
)


ORCHESTRATION_ROLES = (
    "intent_router",
    "advisor",
    "bpmn",
    "org_chart",
    "dbml",
    "timeline",
    "docs",
    "generic_canvas",
)
PLATFORM_DEFAULT_MODEL = "gpt-5.6-terra"
PLATFORM_DEFAULT_DEPTH = "medium"
ACCEPTANCE_MODEL = "gpt-5.6-luna"
ACCEPTANCE_DEPTH = "low"
OPENAI_API_ORIGIN = "https://api.openai.com"


def _secret_from_file() -> str:
    source = Path(os.environ.get("REAL_AI_OPENAI_ENV_FILE", "")).expanduser()
    if not source.is_file():
        raise RuntimeError("REAL_AI_OPENAI_ENV_FILE must identify a readable manual secret file")
    with source.open("r", encoding="utf-8") as handle:
        for raw_line in handle:
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            if line.startswith("export "):
                line = line[7:].lstrip()
            name, value = line.split("=", 1)
            if name.strip() != "OPENAI_API_KEY":
                continue
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
                value = value[1:-1]
            if value:
                return value
    raise RuntimeError("The configured manual secret file contains no OPENAI_API_KEY")


def _administrative_credit_cap() -> int:
    try:
        value = int(os.environ.get("REAL_AI_GOAL_CREDIT_CAP", "10"))
    except ValueError as exc:
        raise RuntimeError("REAL_AI_GOAL_CREDIT_CAP must be an integer") from exc
    if value != 10:
        raise RuntimeError("Disposable release acceptance requires REAL_AI_GOAL_CREDIT_CAP=10")
    return value


def _write_private_json(path: Path, value: dict[str, str]) -> None:
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        json.dump(value, handle, separators=(",", ":"))


def check_provider_credential() -> None:
    """Verify the manually selected key and acceptance model without generating output."""
    api_key = _secret_from_file()
    request = urllib.request.Request(
        f"{OPENAI_API_ORIGIN}/v1/models/{ACCEPTANCE_MODEL}",
        headers={"Authorization": f"Bearer {api_key}"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            request_id = str(response.headers.get("x-request-id") or "unavailable")
            payload = json.loads(response.read(64 * 1024))
    except urllib.error.HTTPError as exc:
        request_id = str(exc.headers.get("x-request-id") or "unavailable")
        raise RuntimeError(
            f"OpenAI provider preflight failed (HTTP {exc.code}, request_id={request_id})"
        ) from None
    except (urllib.error.URLError, TimeoutError) as exc:
        raise RuntimeError("OpenAI provider preflight could not reach the API") from exc
    finally:
        api_key = ""
    if not isinstance(payload, dict) or payload.get("id") != ACCEPTANCE_MODEL:
        raise RuntimeError("OpenAI provider preflight did not return the required acceptance model")
    print(json.dumps({
        "provider": "openai",
        "model": ACCEPTANCE_MODEL,
        "request_id": request_id,
        "generation_performed": False,
    }, separators=(",", ":")))


async def prepare() -> None:
    if os.environ.get("REAL_AI_DATABASE_CONFIRM") != "disposable-real-ai-database":
        raise RuntimeError("REAL_AI_DATABASE_CONFIRM=disposable-real-ai-database is required")
    if not settings.database_url.startswith("sqlite+aiosqlite:///") or "real-ai-" not in settings.database_url:
        raise RuntimeError("The real-AI browser bootstrap only accepts a marked disposable SQLite database")
    output = Path(os.environ.get("REAL_AI_BOOTSTRAP_OUTPUT", ""))
    if not output.parent.is_dir():
        raise RuntimeError("REAL_AI_BOOTSTRAP_OUTPUT must be inside an existing disposable directory")
    administrative_credit_cap = _administrative_credit_cap()

    api_key = _secret_from_file()
    try:
        async with SessionLocal() as session:
            await ensure_billing_catalog(session, settings.stripe_mode)
            user = await session.scalar(select(User).where(User.email == "demo@example.com"))
            if user is None:
                raise RuntimeError("Run app.seed before preparing the real-AI browser project")
            user.is_platform_admin = True
            organization = await session.scalar(select(Organization).join(
                Project, Project.organization_id == Organization.id,
            ).where(Project.owner_id == user.id).limit(1))
            if organization is None:
                raise RuntimeError("The seeded user's organisation was not found")
            organization.plan_key = "enterprise"
            organization.plan_source = "manual"
            organization.ai_policy = {
                "is_enabled": True,
                "allowed_modes": ["advisor", "plan", "agent", "goal"],
                "max_credit_budget": administrative_credit_cap,
                "allow_file_uploads": False,
            }
            balance = await session.scalar(select(CreditBalance).where(
                CreditBalance.organization_id == organization.id,
            ))
            if balance is None:
                balance = CreditBalance(organization_id=organization.id)
                session.add(balance)
            balance.balance = Decimal("50.00")
            balance.reserved = Decimal("0")
            balance.lifetime_consumed = Decimal("0")

            provider_configuration = await ensure_openai_provider_configuration(
                session,
                encrypted_api_key="",
                plaintext_api_key=api_key,
                model_name=PLATFORM_DEFAULT_MODEL,
                support_model_name=ACCEPTANCE_MODEL,
            )
            provider_configuration.is_active = True
            provider_configuration.is_default = True
            provider_configuration.default_model_name = PLATFORM_DEFAULT_MODEL
            provider_configuration.support_model_name = ACCEPTANCE_MODEL
            platform_configuration = await ensure_platform_ai_configuration(
                session,
                model_name=PLATFORM_DEFAULT_MODEL,
                reasoning_effort=PLATFORM_DEFAULT_DEPTH,
                max_credit_budget=administrative_credit_cap,
                allow_file_uploads=False,
            )
            platform_configuration.provider = "openai"
            platform_configuration.support_model_name = ACCEPTANCE_MODEL

            orchestration_overrides = {
                row.role_key: row
                for row in await session.scalars(select(AIOrchestrationOverride))
            }
            for role_key in ORCHESTRATION_ROLES:
                override = orchestration_overrides.get(role_key)
                if override is None:
                    override = AIOrchestrationOverride(role_key=role_key)
                    session.add(override)
                override.is_enabled = True
                override.provider = "openai"
                override.model_name = ACCEPTANCE_MODEL
                override.reasoning_effort = ACCEPTANCE_DEPTH
                override.updated_by_id = user.id

            project = Project(
                name="Real AI specialist acceptance",
                description="Disposable release-gate project for bounded specialist orchestration.",
                owner_id=user.id,
                organization_id=organization.id,
            )
            session.add(project)
            await session.flush()
            board = Board(project_id=project.id, name="AI acceptance canvas", camera={}, layers=[])
            session.add(board)
            session.add(ProjectAIConfiguration(
                project_id=project.id,
                is_enabled=True,
                default_mode="plan",
                allowed_modes=["advisor", "plan", "agent", "goal"],
                max_credit_budget=administrative_credit_cap,
                allowed_model_names=[PLATFORM_DEFAULT_MODEL, ACCEPTANCE_MODEL],
                allowed_model_ids=[
                    f"openai:{PLATFORM_DEFAULT_MODEL}",
                    f"openai:{ACCEPTANCE_MODEL}",
                ],
                write_policy="governed_review",
            ))
            await session.commit()
            _write_private_json(output, {
                "email": "demo@example.com",
                "password": "demo-password",
                "project_id": str(project.id),
                "board_id": str(board.id),
                "project_url": f"/projects/{project.id}/boards/{board.id}",
                "platform_default_model": PLATFORM_DEFAULT_MODEL,
                "platform_default_depth": PLATFORM_DEFAULT_DEPTH,
                "model": ACCEPTANCE_MODEL,
                "depth": ACCEPTANCE_DEPTH,
                "administrative_credit_cap": administrative_credit_cap,
            })
    finally:
        api_key = ""


if __name__ == "__main__":
    if sys.argv[1:] == ["--check-provider"]:
        check_provider_credential()
    elif sys.argv[1:]:
        raise RuntimeError("Unsupported argument")
    else:
        asyncio.run(prepare())
