from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx
from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from .ai_provider_credentials import decrypt_provider_credential
from .database import SessionLocal
from .models import (
    AIPlatformConfiguration,
    AIProviderConfiguration,
    AIProviderCostSnapshot,
    AIUsageEvent,
    Organization,
    PlatformAuditEvent,
)


RANGE_KEYS = ("24h", "7d", "30d", "12m", "all")
COST_SYNC_REFRESH_DAYS = 7
COST_SYNC_BACKFILL_DAYS = 366
COST_SYNC_PAGE_LIMIT = 100


class ProviderCostSyncError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class DashboardRange:
    key: str
    start: datetime
    end: datetime
    bucket: str
    previous_start: datetime | None
    previous_end: datetime | None


def _utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _month_start(value: datetime, offset: int = 0) -> datetime:
    month_index = value.year * 12 + value.month - 1 + offset
    year, month_zero = divmod(month_index, 12)
    return datetime(year, month_zero + 1, 1, tzinfo=timezone.utc)


async def dashboard_range(
    session: AsyncSession,
    key: str,
    *,
    now: datetime | None = None,
) -> DashboardRange:
    now = _utc(now or datetime.now(timezone.utc))
    if key not in RANGE_KEYS:
        raise ValueError("Unsupported AI usage dashboard range")
    if key == "24h":
        start, bucket = now - timedelta(hours=24), "hour"
        previous_start, previous_end = start - timedelta(hours=24), start
    elif key == "7d":
        start, bucket = now - timedelta(days=7), "day"
        previous_start, previous_end = start - timedelta(days=7), start
    elif key == "30d":
        start, bucket = now - timedelta(days=30), "day"
        previous_start, previous_end = start - timedelta(days=30), start
    elif key == "12m":
        start, bucket = _month_start(now, -11), "month"
        previous_start, previous_end = _month_start(start, -12), start
    else:
        earliest = await session.scalar(select(func.min(AIUsageEvent.created_at)).where(
            AIUsageEvent.event_type == "consumption"
        ))
        start = _utc(earliest) if earliest else datetime(now.year, 1, 1, tzinfo=timezone.utc)
        start = datetime(start.year, 1, 1, tzinfo=timezone.utc)
        bucket = "year"
        previous_start = previous_end = None
    return DashboardRange(key, start, now, bucket, previous_start, previous_end)


def _bucket_expression(session: AsyncSession, column: Any, bucket: str) -> Any:
    dialect = session.bind.dialect.name if session.bind is not None else "sqlite"
    if dialect == "sqlite":
        formats = {
            "hour": "%Y-%m-%dT%H:00:00Z",
            "day": "%Y-%m-%dT00:00:00Z",
            "month": "%Y-%m-01T00:00:00Z",
            "year": "%Y-01-01T00:00:00Z",
        }
        return func.strftime(formats[bucket], column)
    return func.date_trunc(bucket, column)


def _parse_bucket(value: Any) -> datetime:
    if isinstance(value, datetime):
        return _utc(value)
    text = str(value)
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    return _utc(datetime.fromisoformat(text))


def _next_bucket(value: datetime, bucket: str) -> datetime:
    if bucket == "hour":
        return value + timedelta(hours=1)
    if bucket == "day":
        return value + timedelta(days=1)
    if bucket == "month":
        return _month_start(value, 1)
    return datetime(value.year + 1, 1, 1, tzinfo=timezone.utc)


def _bucket_floor(value: datetime, bucket: str) -> datetime:
    value = _utc(value)
    if bucket == "hour":
        return value.replace(minute=0, second=0, microsecond=0)
    if bucket == "day":
        return value.replace(hour=0, minute=0, second=0, microsecond=0)
    if bucket == "month":
        return datetime(value.year, value.month, 1, tzinfo=timezone.utc)
    return datetime(value.year, 1, 1, tzinfo=timezone.utc)


def _decimal(value: Any) -> Decimal:
    try:
        result = Decimal(str(value or "0"))
    except (InvalidOperation, ValueError, TypeError) as error:
        raise ProviderCostSyncError("Provider cost response contained an invalid amount") from error
    if not result.is_finite():
        raise ProviderCostSyncError("Provider cost response contained a non-finite amount")
    return result


def _money(value: Decimal | Any) -> str:
    return format(Decimal(value or 0).quantize(Decimal("0.000001")), "f")


def _billable_expression() -> Any:
    value = AIUsageEvent.input_tokens - AIUsageEvent.cached_input_tokens + AIUsageEvent.output_tokens
    return case((value > 0, value), else_=0)


async def _usage_summary(
    session: AsyncSession,
    *,
    start: datetime,
    end: datetime,
    credential_source: str,
    provider: str = "",
    model: str = "",
) -> dict[str, Any]:
    filters = [
        AIUsageEvent.event_type == "consumption",
        AIUsageEvent.credential_source == credential_source,
        AIUsageEvent.created_at >= start,
        AIUsageEvent.created_at < end,
    ]
    if provider:
        filters.append(AIUsageEvent.provider == provider)
    if model:
        filters.append(AIUsageEvent.model_name == model)
    row = (await session.execute(select(
        func.count(AIUsageEvent.id),
        func.coalesce(func.sum(AIUsageEvent.input_tokens), 0),
        func.coalesce(func.sum(AIUsageEvent.output_tokens), 0),
        func.coalesce(func.sum(AIUsageEvent.cached_input_tokens), 0),
        func.coalesce(func.sum(_billable_expression()), 0),
        func.coalesce(func.sum(AIUsageEvent.actual_cost_usd), 0),
    ).where(*filters))).one()
    calls, input_tokens, output_tokens, cached_tokens, billable_tokens, cost = row
    billable = int(billable_tokens or 0)
    cost_value = Decimal(cost or 0)
    return {
        "calls": int(calls or 0),
        "input_tokens": int(input_tokens or 0),
        "output_tokens": int(output_tokens or 0),
        "cached_input_tokens": int(cached_tokens or 0),
        "billable_tokens": billable,
        "metered_cost_usd": _money(cost_value),
        "effective_cost_per_million_tokens_usd": _money(
            cost_value * Decimal(1_000_000) / Decimal(billable) if billable else Decimal(0)
        ),
    }


def _delta(current: int | Decimal, previous: int | Decimal) -> float | None:
    if previous == 0:
        return None if current == 0 else 100.0
    return round(float((Decimal(current) - Decimal(previous)) / abs(Decimal(previous)) * 100), 2)


async def _usage_series(
    session: AsyncSession,
    *,
    period: DashboardRange,
    credential_source: str,
    provider: str,
    model: str,
) -> list[dict[str, Any]]:
    bucket_expr = _bucket_expression(session, AIUsageEvent.created_at, period.bucket).label("bucket")
    filters = [
        AIUsageEvent.event_type == "consumption",
        AIUsageEvent.credential_source == credential_source,
        AIUsageEvent.created_at >= period.start,
        AIUsageEvent.created_at < period.end,
    ]
    if provider:
        filters.append(AIUsageEvent.provider == provider)
    if model:
        filters.append(AIUsageEvent.model_name == model)
    rows = (await session.execute(select(
        bucket_expr,
        AIUsageEvent.provider,
        func.count(AIUsageEvent.id),
        func.coalesce(func.sum(AIUsageEvent.input_tokens), 0),
        func.coalesce(func.sum(AIUsageEvent.output_tokens), 0),
        func.coalesce(func.sum(AIUsageEvent.cached_input_tokens), 0),
        func.coalesce(func.sum(_billable_expression()), 0),
        func.coalesce(func.sum(AIUsageEvent.actual_cost_usd), 0),
    ).where(*filters).group_by(bucket_expr, AIUsageEvent.provider).order_by(bucket_expr, AIUsageEvent.provider))).all()
    indexed = {(_parse_bucket(row[0]), row[1]): row[2:] for row in rows}
    providers = sorted({str(row[1]) for row in rows}) or ([provider] if provider else [])
    result: list[dict[str, Any]] = []
    cursor = _bucket_floor(period.start, period.bucket)
    while cursor < period.end:
        for provider_name in providers or [""]:
            values = indexed.get((cursor, provider_name), (0, 0, 0, 0, 0, Decimal(0)))
            result.append({
                "bucket_start": cursor.isoformat(),
                "provider": provider_name,
                "calls": int(values[0] or 0),
                "input_tokens": int(values[1] or 0),
                "output_tokens": int(values[2] or 0),
                "cached_input_tokens": int(values[3] or 0),
                "billable_tokens": int(values[4] or 0),
                "metered_cost_usd": _money(values[5]),
            })
        cursor = _next_bucket(cursor, period.bucket)
    return result


async def _breakdowns(
    session: AsyncSession,
    *,
    period: DashboardRange,
    credential_source: str,
    provider: str,
    model: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    filters = [
        AIUsageEvent.event_type == "consumption",
        AIUsageEvent.credential_source == credential_source,
        AIUsageEvent.created_at >= period.start,
        AIUsageEvent.created_at < period.end,
    ]
    if provider:
        filters.append(AIUsageEvent.provider == provider)
    if model:
        filters.append(AIUsageEvent.model_name == model)
    rows = (await session.execute(select(
        AIUsageEvent.provider,
        AIUsageEvent.model_name,
        func.count(AIUsageEvent.id),
        func.coalesce(func.sum(_billable_expression()), 0),
        func.coalesce(func.sum(AIUsageEvent.actual_cost_usd), 0),
    ).where(*filters).group_by(AIUsageEvent.provider, AIUsageEvent.model_name).order_by(
        func.sum(AIUsageEvent.actual_cost_usd).desc(), AIUsageEvent.provider, AIUsageEvent.model_name
    ))).all()
    models = [{
        "provider": row[0], "model": row[1], "calls": int(row[2] or 0),
        "billable_tokens": int(row[3] or 0), "metered_cost_usd": _money(row[4]),
        "cost_basis": "metered",
    } for row in rows]
    organization_rows = (await session.execute(select(
        Organization.id,
        Organization.name,
        func.count(AIUsageEvent.id),
        func.coalesce(func.sum(_billable_expression()), 0),
        func.coalesce(func.sum(AIUsageEvent.actual_cost_usd), 0),
    ).join(AIUsageEvent, AIUsageEvent.organization_id == Organization.id).where(*filters).group_by(
        Organization.id, Organization.name
    ).order_by(func.sum(AIUsageEvent.actual_cost_usd).desc()).limit(20))).all()
    organizations = [{
        "id": str(row[0]), "name": row[1], "calls": int(row[2] or 0),
        "billable_tokens": int(row[3] or 0), "metered_cost_usd": _money(row[4]),
    } for row in organization_rows]
    return models, organizations


async def _available_filters(session: AsyncSession, credential_source: str) -> dict[str, list[str]]:
    rows = (await session.execute(select(
        AIUsageEvent.provider, AIUsageEvent.model_name
    ).where(
        AIUsageEvent.event_type == "consumption",
        AIUsageEvent.credential_source == credential_source,
    ).distinct().order_by(AIUsageEvent.provider, AIUsageEvent.model_name))).all()
    return {
        "providers": sorted({str(row[0]) for row in rows if row[0]}),
        "models": sorted({str(row[1]) for row in rows if row[1]}),
    }


async def _reconciliation(
    session: AsyncSession,
    *,
    period: DashboardRange,
    provider_filter: str,
    model_filter: str,
    tolerance_usd: Decimal,
    tolerance_percent: Decimal,
) -> dict[str, Any]:
    configurations = list(await session.scalars(select(AIProviderConfiguration).where(
        AIProviderConfiguration.cost_sync_enabled.is_(True)
    ).order_by(AIProviderConfiguration.provider)))
    if provider_filter:
        configurations = [item for item in configurations if item.provider == provider_filter]
    if model_filter:
        return {
            "applicable": False,
            "reason": "Provider-reported costs cannot be attributed exactly to an individual model.",
            "provider_reported_cost_usd": None,
            "metered_covered_cost_usd": None,
            "variance_usd": None,
            "drift": False,
            "providers": [],
            "series": [],
        }
    completed_end = period.end.replace(hour=0, minute=0, second=0, microsecond=0)
    end = min(period.end, completed_end)
    if end <= period.start:
        return {
            "applicable": False, "reason": "Provider reports cover completed UTC days only.",
            "provider_reported_cost_usd": None, "metered_covered_cost_usd": None,
            "variance_usd": None, "drift": False, "providers": [], "series": [],
        }
    provider_results: list[dict[str, Any]] = []
    external_series: list[dict[str, Any]] = []
    total_reported = Decimal(0)
    total_metered = Decimal(0)
    covered_bucket_count = 0
    for configuration in configurations:
        snapshots = list(await session.scalars(select(AIProviderCostSnapshot).where(
            AIProviderCostSnapshot.provider == configuration.provider,
            AIProviderCostSnapshot.scope_id == configuration.cost_scope_id,
            AIProviderCostSnapshot.bucket_start >= period.start,
            AIProviderCostSnapshot.bucket_end <= end,
        ).order_by(AIProviderCostSnapshot.bucket_start)))
        covered_days = [item.bucket_start for item in snapshots]
        covered_bucket_count += len(snapshots)
        reported = sum((Decimal(item.reported_cost_usd) for item in snapshots), Decimal(0))
        metered = Decimal(0)
        if snapshots:
            value = await session.scalar(select(func.coalesce(func.sum(AIUsageEvent.actual_cost_usd), 0)).where(
                AIUsageEvent.event_type == "consumption",
                AIUsageEvent.credential_source == "platform",
                AIUsageEvent.provider == configuration.provider,
                or_(*(
                    and_(
                        AIUsageEvent.created_at >= snapshot.bucket_start,
                        AIUsageEvent.created_at < snapshot.bucket_end,
                    )
                    for snapshot in snapshots
                )),
            ))
            metered = Decimal(value or 0)
        variance = reported - metered
        threshold = max(tolerance_usd, abs(reported) * tolerance_percent / Decimal(100))
        drift = abs(variance) > threshold
        total_reported += reported
        total_metered += metered
        provider_results.append({
            "provider": configuration.provider,
            "scope_id": configuration.cost_scope_id,
            "scope_warning": not bool(configuration.cost_scope_id),
            "status": configuration.cost_sync_status,
            "error": configuration.cost_sync_error,
            "last_synced_at": configuration.cost_sync_completed_at.isoformat() if configuration.cost_sync_completed_at else None,
            "covered_from": min(covered_days).isoformat() if covered_days else None,
            "covered_through": configuration.cost_sync_through.isoformat() if configuration.cost_sync_through else None,
            "provider_reported_cost_usd": _money(reported),
            "metered_covered_cost_usd": _money(metered),
            "variance_usd": _money(variance),
            "threshold_usd": _money(threshold),
            "drift": drift,
        })
        grouped: dict[datetime, Decimal] = defaultdict(Decimal)
        for snapshot in snapshots:
            grouped[_bucket_floor(_utc(snapshot.bucket_start), period.bucket)] += Decimal(snapshot.reported_cost_usd)
        external_series.extend({
            "bucket_start": bucket.isoformat(),
            "provider": configuration.provider,
            "reported_cost_usd": _money(cost),
        } for bucket, cost in sorted(grouped.items()))
    total_variance = total_reported - total_metered
    total_threshold = max(tolerance_usd, abs(total_reported) * tolerance_percent / Decimal(100))
    has_coverage = covered_bucket_count > 0
    return {
        "applicable": bool(configurations) and has_coverage,
        "reason": (
            "" if has_coverage
            else "Awaiting the first completed-day provider report." if configurations
            else "Configure a provider cost-report key to reconcile spend."
        ),
        "provider_reported_cost_usd": _money(total_reported) if has_coverage else None,
        "metered_covered_cost_usd": _money(total_metered) if has_coverage else None,
        "variance_usd": _money(total_variance) if has_coverage else None,
        "threshold_usd": _money(total_threshold),
        "drift": has_coverage and abs(total_variance) > total_threshold,
        "providers": provider_results,
        "series": external_series,
    }


async def build_usage_dashboard(
    session: AsyncSession,
    *,
    range_key: str,
    account_view: str,
    provider: str = "",
    model: str = "",
    now: datetime | None = None,
) -> dict[str, Any]:
    if account_view not in {"platform", "organization"}:
        raise ValueError("Unsupported AI account view")
    period = await dashboard_range(session, range_key, now=now)
    summary = await _usage_summary(
        session, start=period.start, end=period.end, credential_source=account_view,
        provider=provider, model=model,
    )
    previous = None
    if period.previous_start and period.previous_end:
        previous = await _usage_summary(
            session, start=period.previous_start, end=period.previous_end,
            credential_source=account_view, provider=provider, model=model,
        )
    comparison = None
    if previous:
        comparison = {
            "calls_percent": _delta(summary["calls"], previous["calls"]),
            "billable_tokens_percent": _delta(summary["billable_tokens"], previous["billable_tokens"]),
            "metered_cost_percent": _delta(
                Decimal(summary["metered_cost_usd"]), Decimal(previous["metered_cost_usd"])
            ) if account_view == "platform" else None,
            "effective_cost_percent": _delta(
                Decimal(summary["effective_cost_per_million_tokens_usd"]),
                Decimal(previous["effective_cost_per_million_tokens_usd"]),
            ) if account_view == "platform" else None,
        }
    config = await session.scalar(select(AIPlatformConfiguration).where(
        AIPlatformConfiguration.singleton_key == "platform"
    ))
    tolerance_usd = Decimal(config.ai_cost_variance_tolerance_usd if config else Decimal("0.01"))
    tolerance_percent = Decimal(config.ai_cost_variance_tolerance_percent if config else Decimal("1"))
    reconciliation = (
        await _reconciliation(
            session, period=period, provider_filter=provider, model_filter=model,
            tolerance_usd=tolerance_usd, tolerance_percent=tolerance_percent,
        ) if account_view == "platform" else {
            "applicable": False,
            "reason": "Organisation-owned provider accounts are usage-only and do not charge Costruct.",
            "provider_reported_cost_usd": None,
            "metered_covered_cost_usd": None,
            "variance_usd": None,
            "drift": False,
            "providers": [],
            "series": [],
        }
    )
    month_start = _month_start(period.end)
    month_summary = await _usage_summary(
        session, start=month_start, end=period.end, credential_source="platform"
    )
    month_cost = Decimal(month_summary["metered_cost_usd"])
    budget = Decimal(config.monthly_ai_budget_usd) if config and config.monthly_ai_budget_usd is not None else None
    next_month = _month_start(period.end, 1)
    elapsed = max(1.0, (period.end - month_start).total_seconds())
    total_month = max(elapsed, (next_month - month_start).total_seconds())
    forecast = month_cost * Decimal(str(total_month / elapsed))
    budget_percent = float(month_cost / budget * 100) if budget else None
    if budget is None:
        budget_status = "not_configured"
    elif month_cost >= budget:
        budget_status = "exceeded"
    elif month_cost >= budget * Decimal("0.8"):
        budget_status = "warning"
    elif forecast >= budget:
        budget_status = "at_risk"
    else:
        budget_status = "healthy"
    model_breakdown, organizations = await _breakdowns(
        session, period=period, credential_source=account_view, provider=provider, model=model
    )
    return {
        "generated_at": period.end.isoformat(),
        "timezone": "UTC",
        "range": {
            "key": period.key,
            "bucket": period.bucket,
            "start": period.start.isoformat(),
            "end": period.end.isoformat(),
            "previous_start": period.previous_start.isoformat() if period.previous_start else None,
            "previous_end": period.previous_end.isoformat() if period.previous_end else None,
        },
        "account_view": account_view,
        "filters": {"provider": provider, "model": model},
        "available_filters": await _available_filters(session, account_view),
        "summary": summary,
        "previous": previous,
        "comparison": comparison,
        "series": await _usage_series(
            session, period=period, credential_source=account_view, provider=provider, model=model
        ),
        "breakdowns": {"models": model_breakdown, "organizations": organizations},
        "budget": {
            "monthly_budget_usd": _money(budget) if budget is not None else None,
            "month_to_date_usd": _money(month_cost),
            "projected_month_end_usd": _money(forecast),
            "percent_used": round(budget_percent, 2) if budget_percent is not None else None,
            "status": budget_status,
        },
        "reconciliation": reconciliation,
        "settings": {
            "variance_tolerance_usd": _money(tolerance_usd),
            "variance_tolerance_percent": format(tolerance_percent, "f"),
        },
    }


async def cost_monitoring_metric_values(
    session: AsyncSession,
    *,
    now: datetime | None = None,
    config: AIPlatformConfiguration | None = None,
    month_cost: Decimal | None = None,
) -> dict[str, Any]:
    """Return only fixed-cardinality values needed by the Prometheus scrape."""
    now = _utc(now or datetime.now(timezone.utc))
    if config is None:
        config = await session.scalar(select(AIPlatformConfiguration).where(
            AIPlatformConfiguration.singleton_key == "platform"
        ))
    if month_cost is None:
        month_start = _month_start(now)
        month_cost = Decimal(await session.scalar(select(func.coalesce(func.sum(AIUsageEvent.actual_cost_usd), 0)).where(
            AIUsageEvent.event_type == "consumption",
            AIUsageEvent.credential_source == "platform",
            AIUsageEvent.created_at >= month_start,
            AIUsageEvent.created_at < now,
        )) or 0)
    budget = Decimal(config.monthly_ai_budget_usd) if config and config.monthly_ai_budget_usd is not None else None
    period = await dashboard_range(session, "30d", now=now)
    reconciliation = await _reconciliation(
        session,
        period=period,
        provider_filter="",
        model_filter="",
        tolerance_usd=Decimal(config.ai_cost_variance_tolerance_usd if config else Decimal("0.01")),
        tolerance_percent=Decimal(config.ai_cost_variance_tolerance_percent if config else Decimal("1")),
    )
    return {
        "budget_ratio": float(month_cost / budget) if budget else 0,
        "providers": reconciliation["providers"],
    }


def _parse_timestamp(value: Any) -> datetime:
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, timezone.utc)
    text = str(value or "")
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        return _utc(datetime.fromisoformat(text))
    except ValueError as error:
        raise ProviderCostSyncError("Provider cost response contained an invalid timestamp") from error


async def _provider_cost_buckets(
    configuration: AIProviderConfiguration,
    *,
    start: datetime,
    end: datetime,
) -> list[dict[str, Any]]:
    key = decrypt_provider_credential(configuration.encrypted_cost_admin_key)
    buckets: dict[datetime, dict[str, Any]] = {}
    page: str | None = None
    async with httpx.AsyncClient(timeout=30) as client:
        for _ in range(COST_SYNC_PAGE_LIMIT):
            if configuration.provider == "openai":
                params: list[tuple[str, Any]] = [
                    ("start_time", int(start.timestamp())),
                    ("end_time", int(end.timestamp())),
                    ("bucket_width", "1d"),
                    ("limit", 31),
                    ("group_by", "project_id"),
                    ("group_by", "line_item"),
                ]
                if page:
                    params.append(("page", page))
                response = await client.get(
                    "https://api.openai.com/v1/organization/costs",
                    params=params,
                    headers={"Authorization": f"Bearer {key}"},
                )
                source = "openai_costs_api"
            else:
                params = [
                    ("starting_at", start.isoformat().replace("+00:00", "Z")),
                    ("ending_at", end.isoformat().replace("+00:00", "Z")),
                    ("bucket_width", "1d"),
                    ("limit", 31),
                    ("group_by[]", "workspace_id"),
                    ("group_by[]", "description"),
                ]
                if page:
                    params.append(("page", page))
                response = await client.get(
                    "https://api.anthropic.com/v1/organizations/cost_report",
                    params=params,
                    headers={"x-api-key": key, "anthropic-version": "2023-06-01"},
                )
                source = "anthropic_cost_report"
            try:
                response.raise_for_status()
                payload = response.json()
            except (httpx.HTTPError, ValueError) as error:
                raise ProviderCostSyncError(
                    f"{configuration.provider.title()} cost report request failed"
                ) from error
            data = payload.get("data")
            if not isinstance(data, list):
                raise ProviderCostSyncError("Provider cost response did not contain data buckets")
            for raw_bucket in data:
                if not isinstance(raw_bucket, dict):
                    continue
                bucket_start = _parse_timestamp(raw_bucket.get("start_time") or raw_bucket.get("starting_at"))
                bucket_end = _parse_timestamp(raw_bucket.get("end_time") or raw_bucket.get("ending_at"))
                components: list[dict[str, Any]] = []
                total = Decimal(0)
                for result in raw_bucket.get("results") or []:
                    if not isinstance(result, dict):
                        continue
                    scope_value = str(result.get("project_id") or result.get("workspace_id") or "")
                    if configuration.cost_scope_id and scope_value != configuration.cost_scope_id:
                        continue
                    amount_value = result.get("amount")
                    currency = "USD"
                    if isinstance(amount_value, dict):
                        currency = str(amount_value.get("currency") or "USD").upper()
                        amount = _decimal(amount_value.get("value"))
                    else:
                        currency = str(result.get("currency") or "USD").upper()
                        amount = _decimal(amount_value)
                    if currency != "USD":
                        raise ProviderCostSyncError("Provider cost response currency was not USD")
                    # Anthropic reports decimal strings in the currency's lowest
                    # unit (cents for USD); OpenAI reports major currency units.
                    if configuration.provider == "anthropic":
                        amount /= Decimal("100")
                    total += amount
                    components.append({
                        key: value for key, value in result.items()
                        if key not in {"amount"} and isinstance(value, (str, int, float, bool, type(None)))
                    } | {"amount_usd": _money(amount)})
                buckets[bucket_start] = {
                    "bucket_start": bucket_start,
                    "bucket_end": bucket_end,
                    "reported_cost_usd": total,
                    "components": components,
                    "source": source,
                }
            if not payload.get("has_more"):
                return list(sorted(buckets.values(), key=lambda item: item["bucket_start"]))
            page = str(payload.get("next_page") or "")
            if not page:
                raise ProviderCostSyncError("Provider cost pagination token was missing")
    raise ProviderCostSyncError("Provider cost response exceeded the pagination limit")


async def sync_provider_cost_configuration(
    session: AsyncSession,
    configuration: AIProviderConfiguration,
    *,
    now: datetime | None = None,
) -> int:
    now = _utc(now or datetime.now(timezone.utc))
    today = now.date()
    completed_end = datetime.combine(today, datetime.min.time(), tzinfo=timezone.utc)
    target_start = today - timedelta(days=COST_SYNC_BACKFILL_DAYS)
    recent_start = completed_end - timedelta(days=COST_SYNC_REFRESH_DAYS)
    backfill_end_date = configuration.cost_backfill_start or today
    backfill_start_date = max(target_start, backfill_end_date - timedelta(days=31))
    ranges = [(recent_start, completed_end)]
    backfill_start = datetime.combine(backfill_start_date, datetime.min.time(), tzinfo=timezone.utc)
    backfill_end = datetime.combine(backfill_end_date, datetime.min.time(), tzinfo=timezone.utc)
    if backfill_start < backfill_end and backfill_start < recent_start:
        ranges.append((backfill_start, min(backfill_end, recent_start)))
    configuration.cost_sync_status = "syncing"
    configuration.cost_sync_started_at = now
    configuration.cost_sync_error = ""
    await session.flush()
    changed = 0
    for range_start, range_end in ranges:
        if range_start >= range_end:
            continue
        for bucket in await _provider_cost_buckets(
            configuration, start=range_start, end=range_end
        ):
            existing = await session.scalar(select(AIProviderCostSnapshot).where(
                AIProviderCostSnapshot.provider == configuration.provider,
                AIProviderCostSnapshot.scope_id == configuration.cost_scope_id,
                AIProviderCostSnapshot.bucket_start == bucket["bucket_start"],
            ))
            before = Decimal(existing.reported_cost_usd) if existing else None
            if existing is None:
                existing = AIProviderCostSnapshot(
                    provider=configuration.provider,
                    scope_id=configuration.cost_scope_id,
                    bucket_start=bucket["bucket_start"],
                    bucket_end=bucket["bucket_end"],
                    source=bucket["source"],
                )
                session.add(existing)
            existing.bucket_end = bucket["bucket_end"]
            existing.reported_cost_usd = bucket["reported_cost_usd"]
            existing.components = bucket["components"]
            existing.source = bucket["source"]
            existing.fetched_at = now
            if before is None or before != bucket["reported_cost_usd"]:
                changed += 1
    configuration.cost_sync_status = "healthy"
    configuration.cost_sync_requested_at = None
    configuration.cost_sync_completed_at = now
    configuration.cost_sync_through = today - timedelta(days=1)
    configuration.cost_backfill_start = backfill_start_date
    configuration.cost_sync_error = ""
    session.add(PlatformAuditEvent(
        actor_id=None,
        event_type="platform.ai_cost_report_synced",
        entity_type="ai_provider_configuration",
        entity_id=configuration.id,
        data={
            "provider": configuration.provider,
            "scope_configured": bool(configuration.cost_scope_id),
            "changed_buckets": changed,
            "through": configuration.cost_sync_through.isoformat(),
            "backfill_start": configuration.cost_backfill_start.isoformat(),
        },
    ))
    return changed


async def sync_due_ai_provider_costs(*, now: datetime | None = None) -> dict[str, Any]:
    now = _utc(now or datetime.now(timezone.utc))
    result: dict[str, Any] = {"considered": 0, "succeeded": 0, "failed": 0, "changed": 0}
    async with SessionLocal() as session:
        configurations = list(await session.scalars(select(AIProviderConfiguration).where(
            AIProviderConfiguration.cost_sync_enabled.is_(True),
            AIProviderConfiguration.encrypted_cost_admin_key != "",
        ).order_by(AIProviderConfiguration.provider)))
    for configuration_stub in configurations:
        due = (
            configuration_stub.cost_sync_requested_at is not None
            or configuration_stub.cost_sync_completed_at is None
            or _utc(configuration_stub.cost_sync_completed_at) < now - timedelta(hours=23)
            or (configuration_stub.cost_backfill_start or now.date()) > now.date() - timedelta(days=COST_SYNC_BACKFILL_DAYS)
        )
        if not due:
            continue
        result["considered"] += 1
        async with SessionLocal() as session:
            configuration = await session.scalar(select(AIProviderConfiguration).where(
                AIProviderConfiguration.id == configuration_stub.id
            ).with_for_update())
            if configuration is None:
                continue
            try:
                changed = await sync_provider_cost_configuration(session, configuration, now=now)
                result["changed"] += changed
                result["succeeded"] += 1
            except Exception as error:
                configuration.cost_sync_status = "failed"
                configuration.cost_sync_error = str(error)[:500]
                configuration.cost_sync_requested_at = None
                session.add(PlatformAuditEvent(
                    actor_id=None,
                    event_type="platform.ai_cost_report_sync_failed",
                    entity_type="ai_provider_configuration",
                    entity_id=configuration.id,
                    data={"provider": configuration.provider, "error_type": type(error).__name__},
                ))
                result["failed"] += 1
            await session.commit()
    return result
