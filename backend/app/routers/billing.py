from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import stripe
from fastapi import APIRouter, Depends, Header, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import billing
from ..billing_catalog_seed import ensure_billing_catalog
from ..config import settings
from ..database import get_session
from ..dependencies import get_current_user, project_role, require_platform_admin
from ..billing_catalog_seed import CURRENT_PRICE_CATALOG_VERSION, SELF_HOSTED_MIN_PAID_SEATS
from ..entitlements import (
    MAX_SELF_SERVICE_EDITORS,
    active_entitlement_override,
    effective_plan_key,
    effective_plan_source,
    organization_editors_in_use,
)
from ..models import (
    Board,
    CreditBalance,
    CreditCheckoutAttempt,
    CreditPack,
    Organization,
    OrganizationMembership,
    OrganizationSubscription,
    PlatformAuditEvent,
    Project,
    SelfHostedLicence,
    SubscriptionPrice,
    SubscriptionTier,
    User,
)
from ..product_catalog import self_hosted_checkout_enabled
from ..self_hosted_licence import LicenceError, licence_document, sign_licence
from ..schemas import BillingCheckoutCreate, BillingCheckoutReconcile, BillingSeatsUpdate, CreditPackCheckoutCreate

router = APIRouter(tags=["billing"])
legacy_router = APIRouter(tags=["billing compatibility"])
logger = logging.getLogger(__name__)


def aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


async def require_billing_admin(
    session: AsyncSession,
    organization_id: UUID,
    user: User,
    *,
    lock: bool = False,
) -> tuple[Organization, str]:
    statement = (
        select(Organization, OrganizationMembership.role)
        .join(OrganizationMembership, OrganizationMembership.organization_id == Organization.id)
        .where(
            Organization.id == organization_id,
            OrganizationMembership.user_id == user.id,
            OrganizationMembership.role.in_(("owner", "administrator")),
        )
    )
    row = (await session.execute(statement.with_for_update() if lock else statement)).first()
    if not row:
        raise HTTPException(status_code=404, detail="Organisation not found")
    return row


async def validated_checkout_return_path(
    session: AsyncSession,
    organization: Organization,
    user: User,
    value: str | None,
) -> str | None:
    """Accept only a canvas the buyer can access in the billed organisation."""

    if value is None:
        return None
    parts = value.split("/")
    if len(parts) != 5 or parts[0] or parts[1] != "projects" or parts[3] != "boards":
        raise HTTPException(status_code=422, detail={"code": "invalid_checkout_return"})
    try:
        project_id = UUID(parts[2])
        board_id = UUID(parts[4])
    except ValueError:
        raise HTTPException(status_code=422, detail={"code": "invalid_checkout_return"}) from None
    board_exists = await session.scalar(
        select(Board.id)
        .join(Project, Project.id == Board.project_id)
        .where(
            Board.id == board_id,
            Board.project_id == project_id,
            Board.deleted_at.is_(None),
            Project.organization_id == organization.id,
            Project.deleted_at.is_(None),
        )
    )
    if not board_exists or await project_role(session, project_id, user.id) is None:
        raise HTTPException(status_code=422, detail={"code": "invalid_checkout_return"})
    return f"/projects/{project_id}/boards/{board_id}"


def licence_view(licence: SelfHostedLicence | None) -> dict | None:
    if licence is None:
        return None
    return {
        "id": str(licence.id),
        "source": licence.source,
        "plan_key": licence.plan_key,
        "status": licence.status,
        "editor_allowance": licence.editor_allowance,
        "update_channel": licence.update_channel,
        "updates_covered_until": (
            aware(licence.updates_covered_until).isoformat() if licence.updates_covered_until else None
        ),
        "last_covered_release": licence.last_covered_release,
        "lapsed_at": aware(licence.lapsed_at).isoformat() if licence.lapsed_at else None,
    }


async def latest_licence(session: AsyncSession, organization_id: UUID) -> SelfHostedLicence | None:
    return await session.scalar(
        select(SelfHostedLicence)
        .where(
            SelfHostedLicence.organization_id == organization_id,
            SelfHostedLicence.mode == settings.stripe_mode,
        )
        .order_by(
            (SelfHostedLicence.status == "active").desc(),
            SelfHostedLicence.updated_at.desc(),
        )
        .limit(1)
    )


async def billing_state(
    session: AsyncSession,
    organization: Organization,
    item: OrganizationSubscription | None,
    balance: CreditBalance | None,
    *,
    return_to: str | None = None,
) -> dict:
    return subscription_view(
        organization, item, balance, return_to=return_to,
        licence=await latest_licence(session, organization.id),
        editors_in_use=await organization_editors_in_use(session, organization.id),
    )


def subscription_view(
    organization: Organization,
    item: OrganizationSubscription | None,
    balance: CreditBalance | None = None,
    *,
    return_to: str | None = None,
    licence: SelfHostedLicence | None = None,
    editors_in_use: int | None = None,
) -> dict:
    return {
        "organization_id": str(organization.id),
        "return_to": return_to,
        # Editors (owners included) who occupy a seat; per-editor plans bill these.
        "editors_in_use": editors_in_use,
        "billing_enabled": settings.stripe_enabled,
        "configured_mode": settings.stripe_mode,
        "plan_key": effective_plan_key(organization),
        "plan_source": effective_plan_source(organization),
        "credits": {
            "balance_usd": float(balance.balance) if balance else 0,
            "reserved_usd": float(balance.reserved) if balance else 0,
            "available_usd": float(balance.balance - balance.reserved) if balance else 0,
            "lifetime_purchased_usd": float(balance.lifetime_purchased) if balance else 0,
            "lifetime_consumed_usd": float(balance.lifetime_consumed) if balance else 0,
        },
        "self_hosted_licence": licence_view(licence),
        "subscription": None if not item else {
            "status": item.status,
            "mode": item.mode,
            "plan_key": item.plan_key,
            "deployment_type": item.deployment_type,
            "catalog_version": item.catalog_version,
            "pricing_unit": "editor" if item.seat_quantity is not None else "workspace",
            "editor_seats": item.seat_quantity,
            "billing_cycle": item.billing_cycle,
            "cancel_at_period_end": item.cancel_at_period_end,
            "current_period_end": aware(item.current_period_end).isoformat() if item.current_period_end else None,
            "portal_available": bool(item.stripe_customer_id),
            "checkout_pending_until": aware(item.checkout_expires_at).isoformat() if item.checkout_expires_at else None,
            "last_synced_at": aware(item.last_synced_at).isoformat() if item.last_synced_at else None,
        },
    }


def subscription_overview_view(
    organization: Organization,
    role: str,
    item: OrganizationSubscription | None,
    balance: CreditBalance | None,
) -> dict:
    can_manage = role in {"owner", "administrator"}
    if item:
        status = item.status
    elif effective_plan_key(organization) == "free":
        status = "free"
    else:
        status = "managed"
    return {
        "organization_id": str(organization.id),
        "organization_name": organization.name,
        "role": role,
        "plan_key": effective_plan_key(organization),
        "plan_source": effective_plan_source(organization),
        "status": status,
        "deployment_type": item.deployment_type if item else None,
        "billing_cycle": item.billing_cycle if item else None,
        "cancel_at_period_end": bool(item.cancel_at_period_end) if item else False,
        "current_period_end": aware(item.current_period_end).isoformat() if item and item.current_period_end else None,
        "credits": {
            "balance_usd": float(balance.balance) if balance else 0,
            "reserved_usd": float(balance.reserved) if balance else 0,
            "available_usd": float(balance.balance - balance.reserved) if balance else 0,
        },
        "can_manage": can_manage,
        "portal_available": bool(can_manage and item and item.stripe_customer_id),
    }


@router.get("/billing/overview")
async def billing_overview(
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> list[dict]:
    rows = (await session.execute(
        select(Organization, OrganizationMembership.role, OrganizationSubscription, CreditBalance)
        .join(OrganizationMembership, OrganizationMembership.organization_id == Organization.id)
        .outerjoin(OrganizationSubscription, OrganizationSubscription.organization_id == Organization.id)
        .outerjoin(CreditBalance, CreditBalance.organization_id == Organization.id)
        .where(OrganizationMembership.user_id == user.id)
        .order_by(Organization.name, Organization.id)
    )).all()
    return [subscription_overview_view(organization, role, item, balance) for organization, role, item, balance in rows]


@router.get("/organizations/{organization_id}/billing")
async def organization_billing(
    organization_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    organization, _role = await require_billing_admin(session, organization_id, user)
    item = await session.scalar(select(OrganizationSubscription).where(
        OrganizationSubscription.organization_id == organization.id,
    ))
    balance = await session.scalar(select(CreditBalance).where(CreditBalance.organization_id == organization.id))
    return await billing_state(session, organization, item, balance)


@router.get("/organizations/{organization_id}/billing/self-hosted-licence")
async def download_self_hosted_licence(
    organization_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    """Deliver the signed production licence file to a billing administrator.

    The file is verified offline by the self-hosted deployment; Costruct does
    not receive any usage or deployment data from it.
    """
    organization, _role = await require_billing_admin(session, organization_id, user)
    licence = await latest_licence(session, organization.id)
    if licence is None:
        raise HTTPException(status_code=404, detail={"code": "self_hosted_licence_unavailable"})
    try:
        signed = sign_licence(licence_document(
            organization, licence, issued_at=datetime.now(timezone.utc),
        ))
    except LicenceError as exc:
        raise HTTPException(status_code=503, detail={"code": "self_hosted_licence_signing_unavailable"}) from exc
    session.add(PlatformAuditEvent(
        actor_id=user.id,
        event_type="organization.self_hosted_licence_issued",
        entity_type="organization",
        entity_id=organization.id,
        data={"licence_id": str(licence.id), "status": licence.status},
    ))
    await session.commit()
    return signed


@router.post("/organizations/{organization_id}/billing/reconcile")
async def reconcile_checkout_return(
    organization_id: UUID,
    payload: BillingCheckoutReconcile,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    billing.require_stripe_configuration()
    organization, _role = await require_billing_admin(session, organization_id, user)
    item = await session.scalar(
        select(OrganizationSubscription)
        .where(OrganizationSubscription.organization_id == organization.id)
    )
    checkout_session_id = payload.checkout_session_id or (item.stripe_checkout_session_id if item else None)
    if not checkout_session_id:
        raise HTTPException(status_code=404, detail={"code": "checkout_session_unavailable"})
    # Do not retain database locks or an open read transaction across Stripe
    # network calls. The organisation and subscription are re-authorized and
    # locked, in that order, immediately before applying the result.
    await session.commit()
    try:
        checkout = await billing.retrieve_checkout_session(checkout_session_id)
        if billing.stripe_id(checkout) != checkout_session_id:
            raise billing.BillingReconciliationError("Stripe returned a different Checkout Session")
        livemode = bool(checkout.get("livemode"))
        if livemode != (settings.stripe_mode == "live"):
            raise billing.BillingReconciliationError("Checkout Session mode conflicts with billing configuration")
        metadata = billing.as_dict(checkout.get("metadata") or {})
        if str(metadata.get("organization_id") or "") != str(organization.id):
            raise billing.BillingReconciliationError("Checkout Session belongs to another organisation")
        checkout_kind = str(metadata.get("checkout_kind") or "subscription")
        checkout_status = str(checkout.get("status") or "")
        if payload.cancelled and checkout_status == "open":
            await billing.expire_checkout_session(checkout_session_id)

        organization, _role = await require_billing_admin(session, organization_id, user, lock=True)
        item = await session.scalar(
            select(OrganizationSubscription)
            .where(OrganizationSubscription.organization_id == organization.id)
            .with_for_update()
        )
        if payload.cancelled and checkout_status == "open":
            if checkout_kind == "credits":
                await billing.apply_checkout_failure(session, {
                    "id": f"return-cancel-{checkout_session_id}",
                    "type": "checkout.session.expired",
                    "created": int(datetime.now(timezone.utc).timestamp()),
                    "livemode": livemode,
                }, checkout, status="checkout_cancelled")
            elif item and item.stripe_checkout_session_id == checkout_session_id:
                item.status = "checkout_cancelled"
                item.checkout_expires_at = datetime.now(timezone.utc)
                item.last_synced_at = datetime.now(timezone.utc)
        elif checkout_status == "complete":
            await billing.apply_checkout_event(session, {
                "id": f"return-reconcile-{checkout_session_id}",
                "type": "checkout.session.completed",
                "created": int(datetime.now(timezone.utc).timestamp()),
                "livemode": livemode,
            }, checkout)
        elif checkout_status == "expired":
            if checkout_kind == "credits":
                await billing.apply_checkout_failure(session, {
                    "id": f"return-expired-{checkout_session_id}",
                    "type": "checkout.session.expired",
                    "created": int(datetime.now(timezone.utc).timestamp()),
                    "livemode": livemode,
                }, checkout, status="checkout_expired")
            elif item and item.stripe_checkout_session_id == checkout_session_id:
                item.status = "checkout_expired"
                item.last_synced_at = datetime.now(timezone.utc)
        elif checkout_kind != "credits" and item and item.stripe_checkout_session_id == checkout_session_id:
            item.status = "checkout_pending"
            item.checkout_expires_at = billing.from_unix(checkout.get("expires_at")) or item.checkout_expires_at
            item.last_synced_at = datetime.now(timezone.utc)
        await session.commit()
    except (stripe.StripeError, billing.BillingReconciliationError) as exc:
        await session.rollback()
        logger.exception("Stripe checkout reconciliation failed: organization_id=%s", organization.id)
        raise HTTPException(status_code=502, detail={"code": "billing_reconciliation_failed"}) from exc

    await session.refresh(organization)
    item = await session.scalar(select(OrganizationSubscription).where(
        OrganizationSubscription.organization_id == organization.id,
    ))
    attempt = await session.scalar(select(CreditCheckoutAttempt).where(
        CreditCheckoutAttempt.organization_id == organization.id,
        CreditCheckoutAttempt.mode == settings.stripe_mode,
        CreditCheckoutAttempt.stripe_checkout_session_id == checkout_session_id,
    ))
    balance = await session.scalar(select(CreditBalance).where(CreditBalance.organization_id == organization.id))
    return_to = attempt.checkout_return_path if attempt else (
        item.checkout_return_path
        if item and item.stripe_checkout_session_id == checkout_session_id
        else None
    )
    return await billing_state(session, organization, item, balance, return_to=return_to)


@router.post("/organizations/{organization_id}/billing/checkout")
async def create_organization_checkout(
    organization_id: UUID,
    payload: BillingCheckoutCreate,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    billing.require_stripe_configuration()
    organization, _role = await require_billing_admin(session, organization_id, user, lock=True)
    return_to = await validated_checkout_return_path(session, organization, user, payload.return_to)
    await ensure_billing_catalog(session, settings.stripe_mode)
    if payload.deployment_type == "self_hosted" and not self_hosted_checkout_enabled():
        # Never take payment before a production licence can be delivered.
        raise HTTPException(status_code=409, detail={"code": "self_hosted_checkout_unavailable"})
    price = await session.scalar(select(SubscriptionPrice).where(
        SubscriptionPrice.mode == settings.stripe_mode,
        SubscriptionPrice.catalog_version == CURRENT_PRICE_CATALOG_VERSION,
        SubscriptionPrice.plan_key == payload.plan_key,
        SubscriptionPrice.deployment_type == payload.deployment_type,
        SubscriptionPrice.billing_cycle == payload.billing_cycle,
        SubscriptionPrice.is_public.is_(True),
    ))
    if not price:
        raise HTTPException(status_code=404, detail={"code": "subscription_tier_unavailable"})
    selected_price = price.stripe_price_id
    if not selected_price or price.amount_usd <= 0:
        raise HTTPException(status_code=422, detail={"code": "tier_price_unavailable"})
    seats = 1
    if price.pricing_unit == "editor" and price.deployment_type == "self_hosted":
        # Self-hosted use with up to three editors is free; a licence covers
        # every editor from the fourth onwards.
        allowance = await plan_editor_allowance(session, price.plan_key)
        seats = payload.editor_seats or SELF_HOSTED_MIN_PAID_SEATS
        if seats < SELF_HOSTED_MIN_PAID_SEATS:
            raise HTTPException(status_code=422, detail={
                "code": "self_hosted_seats_below_minimum", "minimum": SELF_HOSTED_MIN_PAID_SEATS,
            })
        if seats > allowance:
            raise HTTPException(status_code=422, detail={
                "code": "editor_seats_exceed_plan", "allowance": allowance,
            })
    elif price.pricing_unit == "editor":
        # Charge for at least every editor already in the workspace, and no
        # more than the chosen plan allows.
        editors_in_use = await organization_editors_in_use(session, organization.id)
        allowance = await plan_editor_allowance(session, price.plan_key)
        seats = payload.editor_seats or editors_in_use
        if seats < editors_in_use:
            raise HTTPException(status_code=422, detail={
                "code": "editor_seats_below_editors_in_use", "editors_in_use": editors_in_use,
            })
        if seats > allowance:
            raise HTTPException(status_code=422, detail={
                "code": "editor_seats_exceed_plan", "allowance": allowance,
            })
    credit_pack = None
    if payload.credit_pack_id:
        credit_pack = await session.scalar(select(CreditPack).where(
            CreditPack.id == payload.credit_pack_id,
            CreditPack.mode == settings.stripe_mode,
            CreditPack.is_active.is_(True),
        ))
        if not credit_pack:
            raise HTTPException(status_code=404, detail={"code": "credit_pack_unavailable"})
        if not credit_pack.stripe_price_id:
            raise HTTPException(status_code=422, detail={"code": "credit_pack_price_unavailable"})
    item = await session.scalar(
        select(OrganizationSubscription)
        .where(OrganizationSubscription.organization_id == organization.id)
        .with_for_update()
    )
    now = datetime.now(timezone.utc)
    cart_fingerprint = billing.checkout_cart_fingerprint(
        checkout_kind="subscription",
        mode=settings.stripe_mode,
        organization_id=organization.id,
        plan_key=payload.plan_key,
        deployment_type=payload.deployment_type,
        billing_cycle=payload.billing_cycle,
        subscription_price_id=selected_price,
        editor_seats=seats,
        credit_pack_id=credit_pack.id if credit_pack else None,
        credit_pack_price_id=credit_pack.stripe_price_id if credit_pack else None,
        stripe_customer_id=item.stripe_customer_id if item else None,
        customer_email=None if item and item.stripe_customer_id else user.email,
        frontend_origin=settings.frontend_origin.rstrip("/"),
    )
    if active_entitlement_override(organization) and effective_plan_key(organization) == "enterprise":
        raise HTTPException(status_code=409, detail={"code": "manual_enterprise_plan"})
    if item and item.status in billing.ENTITLED_STATUSES and item.stripe_subscription_id:
        raise HTTPException(status_code=409, detail={"code": "subscription_already_active"})
    if item and item.mode != settings.stripe_mode and (
        item.stripe_customer_id or item.stripe_subscription_id or item.stripe_checkout_session_id
    ):
        raise HTTPException(status_code=409, detail={"code": "subscription_mode_conflict"})
    recover_existing_attempt = False
    if item and item.status in {"checkout_pending", "checkout_completed"}:
        checkout_expires_at = aware(item.checkout_expires_at)
        if item.stripe_checkout_session_id and (
            checkout_expires_at is None or checkout_expires_at > now
        ):
            raise HTTPException(status_code=409, detail={"code": "checkout_already_pending"})
    if (
        item
        and not item.stripe_checkout_session_id
        and item.status in {"checkout_pending", "checkout_completed", "checkout_failed"}
    ):
        attempt_started_at = aware(
            item.checkout_attempt_started_at or item.updated_at or item.created_at
        )
        if attempt_started_at and attempt_started_at <= now - timedelta(hours=24):
            item.status = "checkout_expired"
        else:
            if (
                not item.checkout_idempotency_key
                or item.checkout_cart_fingerprint != cart_fingerprint
            ):
                raise HTTPException(
                    status_code=409,
                    detail={"code": "checkout_recovery_conflict"},
                )
            recover_existing_attempt = True
    if not item:
        item = OrganizationSubscription(
            organization_id=organization.id,
            mode=settings.stripe_mode,
            plan_key=payload.plan_key,
            deployment_type=payload.deployment_type,
            billing_cycle=payload.billing_cycle,
        )
        session.add(item)
        await session.flush()
    if not recover_existing_attempt:
        item.mode = settings.stripe_mode
        item.plan_key = payload.plan_key
        item.deployment_type = payload.deployment_type
        item.billing_cycle = payload.billing_cycle
        # The server-recorded price, not Checkout metadata, decides the plan
        # and deployment during reconciliation.
        item.stripe_price_id = selected_price
        item.catalog_version = price.catalog_version
        item.seat_quantity = seats if price.pricing_unit == "editor" else None
        item.checkout_idempotency_key = (
            f"costruct-checkout-{organization.id.hex}-"
            f"{cart_fingerprint[:16]}-{uuid4().hex}"
        )
        item.checkout_cart_fingerprint = cart_fingerprint
        item.checkout_attempt_started_at = now
        item.stripe_checkout_session_id = None
        item.checkout_expires_at = None
    # Checkout changes underlying billing only; explicit platform overrides persist.
    organization.plan_source = "system"
    item.status = "checkout_pending"
    item.checkout_return_path = return_to
    subscription_id = item.id
    customer_id = item.stripe_customer_id
    idempotency_key = item.checkout_idempotency_key
    await session.commit()

    try:
        checkout = await billing.create_checkout_session(
            organization=organization,
            customer_email=user.email,
            customer_id=customer_id,
            idempotency_key=idempotency_key or "",
            price=price,
            seats=seats,
            credit_pack=credit_pack,
        )
        checkout_id = str(checkout.get("id") or "")
        checkout_url = str(checkout.get("url") or "")
        if not checkout_id or not checkout_url.startswith("https://"):
            raise BillingCheckoutError("Stripe returned an invalid Checkout Session")
    except (stripe.StripeError, BillingCheckoutError) as exc:
        logger.exception("Stripe checkout creation failed: organization_id=%s", organization.id)
        await session.rollback()
        await session.scalar(
            select(Organization.id)
            .where(Organization.id == organization_id)
            .with_for_update()
        )
        item = await session.scalar(
            select(OrganizationSubscription)
            .where(OrganizationSubscription.id == subscription_id)
            .with_for_update()
        )
        if (
            item
            and item.checkout_idempotency_key == idempotency_key
            and not item.stripe_checkout_session_id
            and item.status == "checkout_pending"
        ):
            item.status = "checkout_failed"
        await session.commit()
        raise HTTPException(status_code=502, detail={"code": "stripe_checkout_failed"}) from exc

    await session.scalar(
        select(Organization.id)
        .where(Organization.id == organization_id)
        .with_for_update()
    )
    item = await session.scalar(
        select(OrganizationSubscription)
        .where(OrganizationSubscription.id == subscription_id)
        .with_for_update()
    )
    if not item:
        raise HTTPException(status_code=409, detail={"code": "subscription_state_missing"})
    if item.checkout_idempotency_key != idempotency_key:
        await session.rollback()
        raise HTTPException(status_code=409, detail={"code": "subscription_state_conflict"})
    if item.stripe_checkout_session_id not in {None, checkout_id}:
        await session.rollback()
        raise HTTPException(status_code=409, detail={"code": "subscription_state_conflict"})
    item.stripe_checkout_session_id = checkout_id
    item.stripe_customer_id = billing.stripe_id(checkout.get("customer")) or item.stripe_customer_id
    if item.status not in billing.ENTITLED_STATUSES:
        item.checkout_expires_at = billing.from_unix(checkout.get("expires_at"))
    await session.commit()
    return {"url": checkout_url, "expires_at": item.checkout_expires_at}


@router.post("/organizations/{organization_id}/billing/credits/checkout")
async def create_credit_checkout(
    organization_id: UUID,
    payload: CreditPackCheckoutCreate,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    billing.require_stripe_configuration()
    organization, _role = await require_billing_admin(session, organization_id, user, lock=True)
    return_to = await validated_checkout_return_path(session, organization, user, payload.return_to)
    await ensure_billing_catalog(session, settings.stripe_mode)
    if effective_plan_key(organization) not in {"pro", "team", "enterprise"}:
        raise HTTPException(status_code=403, detail={"code": "subscription_required"})
    pack = await session.scalar(select(CreditPack).where(
        CreditPack.id == payload.credit_pack_id,
        CreditPack.mode == settings.stripe_mode,
        CreditPack.is_active.is_(True),
    ))
    if not pack:
        raise HTTPException(status_code=404, detail={"code": "credit_pack_unavailable"})
    if not pack.stripe_price_id:
        raise HTTPException(status_code=422, detail={"code": "credit_pack_price_unavailable"})
    item = await session.scalar(
        select(OrganizationSubscription)
        .where(
            OrganizationSubscription.organization_id == organization.id,
            OrganizationSubscription.mode == settings.stripe_mode,
        )
        .with_for_update()
    )
    now = datetime.now(timezone.utc)
    cart_fingerprint = billing.checkout_cart_fingerprint(
        checkout_kind="credits",
        mode=settings.stripe_mode,
        organization_id=organization.id,
        credit_pack_id=pack.id,
        credit_pack_price_id=pack.stripe_price_id,
        stripe_customer_id=item.stripe_customer_id if item else None,
        customer_email=None if item and item.stripe_customer_id else user.email,
        frontend_origin=settings.frontend_origin.rstrip("/"),
    )
    attempt = await session.scalar(
        select(CreditCheckoutAttempt)
        .where(
            CreditCheckoutAttempt.organization_id == organization.id,
            CreditCheckoutAttempt.mode == settings.stripe_mode,
            CreditCheckoutAttempt.status.in_((
                "checkout_pending",
                "checkout_payment_pending",
                "checkout_failed",
            )),
        )
        .order_by(CreditCheckoutAttempt.created_at.desc())
        .with_for_update()
    )
    recover_existing_attempt = False
    if attempt and attempt.stripe_checkout_session_id:
        checkout_expires_at = aware(attempt.checkout_expires_at)
        if attempt.status == "checkout_payment_pending" or (
            attempt.status == "checkout_pending"
            and (checkout_expires_at is None or checkout_expires_at > now)
        ):
            raise HTTPException(
                status_code=409,
                detail={"code": "credit_checkout_already_pending"},
            )
        attempt.status = "checkout_expired"
        attempt = None
    elif attempt:
        attempt_started_at = aware(attempt.created_at)
        if attempt_started_at and attempt_started_at <= now - timedelta(hours=24):
            attempt.status = "checkout_expired"
            attempt = None
        elif attempt.cart_fingerprint != cart_fingerprint:
            raise HTTPException(
                status_code=409,
                detail={"code": "credit_checkout_recovery_conflict"},
            )
        else:
            recover_existing_attempt = True
    if not attempt:
        attempt_id = uuid4()
        attempt = CreditCheckoutAttempt(
            id=attempt_id,
            organization_id=organization.id,
            credit_pack_id=pack.id,
            created_by_id=user.id,
            mode=settings.stripe_mode,
            status="checkout_pending",
            idempotency_key=(
                f"costruct-credit-{organization.id.hex}-"
                f"{cart_fingerprint[:16]}-{attempt_id.hex}"
            ),
            cart_fingerprint=cart_fingerprint,
            checkout_return_path=return_to,
        )
        session.add(attempt)
        await session.flush()
    elif recover_existing_attempt:
        attempt.status = "checkout_pending"
        attempt.checkout_return_path = return_to
    attempt_id = attempt.id
    idempotency_key = attempt.idempotency_key
    customer_id = item.stripe_customer_id if item else None
    await session.commit()
    try:
        checkout = await billing.create_credit_pack_checkout_session(
            organization=organization,
            customer_email=user.email,
            customer_id=customer_id,
            pack=pack,
            checkout_attempt_id=attempt_id,
            idempotency_key=idempotency_key,
        )
        checkout_id = str(checkout.get("id") or "")
        checkout_url = str(checkout.get("url") or "")
        if not checkout_id or not checkout_url.startswith("https://"):
            raise BillingCheckoutError("Stripe returned an invalid Checkout Session")
    except (stripe.StripeError, BillingCheckoutError) as exc:
        logger.exception("Stripe credit checkout creation failed: organization_id=%s", organization.id)
        await session.rollback()
        await session.scalar(
            select(Organization.id)
            .where(Organization.id == organization_id)
            .with_for_update()
        )
        attempt = await session.scalar(
            select(CreditCheckoutAttempt)
            .where(CreditCheckoutAttempt.id == attempt_id)
            .with_for_update()
        )
        if (
            attempt
            and attempt.idempotency_key == idempotency_key
            and not attempt.stripe_checkout_session_id
            and attempt.status == "checkout_pending"
        ):
            attempt.status = "checkout_failed"
        await session.commit()
        raise HTTPException(status_code=502, detail={"code": "stripe_checkout_failed"}) from exc

    await session.scalar(
        select(Organization.id)
        .where(Organization.id == organization_id)
        .with_for_update()
    )
    attempt = await session.scalar(
        select(CreditCheckoutAttempt)
        .where(CreditCheckoutAttempt.id == attempt_id)
        .with_for_update()
    )
    if not attempt:
        raise HTTPException(status_code=409, detail={"code": "credit_checkout_state_missing"})
    if attempt.idempotency_key != idempotency_key:
        await session.rollback()
        raise HTTPException(status_code=409, detail={"code": "credit_checkout_state_conflict"})
    if attempt.stripe_checkout_session_id not in {None, checkout_id}:
        await session.rollback()
        raise HTTPException(status_code=409, detail={"code": "credit_checkout_state_conflict"})
    attempt.stripe_checkout_session_id = checkout_id
    if attempt.status != "checkout_completed":
        attempt.checkout_expires_at = billing.from_unix(checkout.get("expires_at"))
    await session.commit()
    return {"url": checkout_url, "expires_at": attempt.checkout_expires_at}


class BillingCheckoutError(RuntimeError):
    pass


@router.post("/organizations/{organization_id}/billing/portal")
async def create_organization_portal(
    organization_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    billing.require_stripe_configuration()
    organization, _role = await require_billing_admin(session, organization_id, user)
    item = await session.scalar(select(OrganizationSubscription).where(
        OrganizationSubscription.organization_id == organization.id,
        OrganizationSubscription.mode == settings.stripe_mode,
    ))
    if not item or not item.stripe_customer_id:
        raise HTTPException(status_code=409, detail={"code": "billing_customer_unavailable"})
    try:
        portal = await billing.create_portal_session(customer_id=item.stripe_customer_id)
        url = str(portal.get("url") or "")
        if not url.startswith("https://"):
            raise BillingCheckoutError("Stripe returned an invalid portal session")
        return {"url": url}
    except (stripe.StripeError, BillingCheckoutError, billing.BillingReconciliationError) as exc:
        logger.exception("Stripe portal creation failed: organization_id=%s", organization.id)
        raise HTTPException(status_code=502, detail={"code": "stripe_portal_failed"}) from exc


async def plan_editor_allowance(session: AsyncSession, plan_key: str) -> int:
    allowance = await session.scalar(select(SubscriptionTier.included_editor_seats).where(
        SubscriptionTier.ref_name == plan_key,
        SubscriptionTier.mode == settings.stripe_mode,
    ))
    return max(1, int(allowance or 1))


async def hosted_plan_price_for_seats(
    session: AsyncSession,
    current: SubscriptionPrice,
    seats: int,
) -> SubscriptionPrice:
    """Keep the current plan, or move Individual up to Team when it grows.

    Hosted Individual and Team cost the same per editor, so the move changes
    only the editor cap.  Self-hosted licences are always Team.
    """
    if seats <= await plan_editor_allowance(session, current.plan_key):
        return current
    for plan_key in ("team",):
        if seats > await plan_editor_allowance(session, plan_key):
            continue
        upgrade = await session.scalar(select(SubscriptionPrice).where(
            SubscriptionPrice.mode == current.mode,
            SubscriptionPrice.catalog_version == current.catalog_version,
            SubscriptionPrice.plan_key == plan_key,
            SubscriptionPrice.deployment_type == current.deployment_type,
            SubscriptionPrice.billing_cycle == current.billing_cycle,
            SubscriptionPrice.pricing_unit == "editor",
            SubscriptionPrice.stripe_price_id != "",
        ))
        if upgrade is not None:
            return upgrade
    raise HTTPException(status_code=422, detail={"code": "editor_seats_exceed_plan", "allowance": MAX_SELF_SERVICE_EDITORS})


@router.post("/organizations/{organization_id}/billing/seats")
async def update_editor_seats(
    organization_id: UUID,
    payload: BillingSeatsUpdate,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    """Change how many editor seats a per-editor subscription or licence pays for."""

    billing.require_stripe_configuration()
    organization, _role = await require_billing_admin(session, organization_id, user)
    item = await session.scalar(select(OrganizationSubscription).where(
        OrganizationSubscription.organization_id == organization.id,
        OrganizationSubscription.mode == settings.stripe_mode,
    ))
    if (
        not item or not item.stripe_subscription_id or item.seat_quantity is None
        or item.status not in billing.ENTITLED_STATUSES
    ):
        raise HTTPException(status_code=409, detail={"code": "editor_seats_unavailable"})
    current_price = await billing.catalog_price_for(session, item.stripe_price_id, mode=settings.stripe_mode)
    if current_price is None or current_price.pricing_unit != "editor":
        raise HTTPException(status_code=409, detail={"code": "editor_seats_unavailable"})
    if current_price.deployment_type == "self_hosted":
        # The hosted workspace's editors are unrelated to the self-hosted
        # deployment; a licence just never drops below the free threshold.
        if payload.editor_seats < SELF_HOSTED_MIN_PAID_SEATS:
            raise HTTPException(status_code=422, detail={
                "code": "self_hosted_seats_below_minimum", "minimum": SELF_HOSTED_MIN_PAID_SEATS,
            })
    else:
        editors_in_use = await organization_editors_in_use(session, organization.id)
        if payload.editor_seats < editors_in_use:
            raise HTTPException(status_code=422, detail={
                "code": "editor_seats_below_editors_in_use", "editors_in_use": editors_in_use,
            })
    target_price = await hosted_plan_price_for_seats(session, current_price, payload.editor_seats)
    previous_seats = int(item.seat_quantity)
    if payload.editor_seats == previous_seats and target_price.id == current_price.id:
        return await billing_state(session, organization, item, await session.scalar(
            select(CreditBalance).where(CreditBalance.organization_id == organization.id)
        ))
    subscription_id = item.stripe_subscription_id
    # Never hold database locks across Stripe calls.
    await session.commit()
    try:
        current = await billing.retrieve_subscription(subscription_id)
        plan_item = billing.subscription_plan_item(current, {current_price.stripe_price_id})
        if not plan_item or not plan_item.get("id"):
            raise billing.BillingReconciliationError("Stripe subscription has no Costruct plan item")
        updated = await billing.update_subscription_seats(
            subscription_id,
            item_id=str(plan_item["id"]),
            price_id=target_price.stripe_price_id,
            seats=payload.editor_seats,
            increase=payload.editor_seats > previous_seats,
            idempotency_key=(
                f"costruct-seats-{organization.id.hex}-{subscription_id}-"
                f"{target_price.stripe_price_id}-{payload.editor_seats}-{uuid4().hex[:8]}"
            ),
        )
        event = {
            "id": f"seat-change-{uuid4().hex}",
            "type": "customer.subscription.updated",
            "created": int(datetime.now(timezone.utc).timestamp()),
            "livemode": settings.stripe_mode == "live",
        }
        await billing.apply_subscription_state(session, event, updated)
        item = await session.scalar(select(OrganizationSubscription).where(
            OrganizationSubscription.organization_id == organization.id,
        ))
        if not item or item.seat_quantity != payload.editor_seats:
            raise billing.BillingReconciliationError("Stripe did not apply the editor seat change")
        session.add(PlatformAuditEvent(
            actor_id=user.id,
            event_type="organization.editor_seats_changed",
            entity_type="organization",
            entity_id=organization.id,
            data={
                "mode": settings.stripe_mode,
                "before": {"seats": previous_seats, "plan_key": current_price.plan_key},
                "after": {"seats": payload.editor_seats, "plan_key": target_price.plan_key},
            },
        ))
        await session.commit()
    except (stripe.StripeError, billing.BillingReconciliationError) as exc:
        await session.rollback()
        logger.exception("Stripe editor seat change failed: organization_id=%s", organization.id)
        raise HTTPException(status_code=502, detail={"code": "stripe_seat_change_failed"}) from exc
    await session.refresh(organization)
    balance = await session.scalar(select(CreditBalance).where(CreditBalance.organization_id == organization.id))
    return await billing_state(session, organization, item, balance)


@router.post("/organizations/{organization_id}/billing/cancel")
async def cancel_organization_subscription(
    organization_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    """Schedule self-service cancellation without cutting off paid access."""

    billing.require_stripe_configuration()
    organization, _role = await require_billing_admin(session, organization_id, user)
    item = await session.scalar(select(OrganizationSubscription).where(
        OrganizationSubscription.organization_id == organization.id,
        OrganizationSubscription.mode == settings.stripe_mode,
    ))
    if not item or not item.stripe_subscription_id:
        raise HTTPException(status_code=409, detail={"code": "billing_subscription_unavailable"})
    if item.status not in billing.ENTITLED_STATUSES:
        raise HTTPException(status_code=409, detail={"code": "subscription_not_active"})
    try:
        current = await billing.schedule_subscription_cancellation(
            item.stripe_subscription_id
        )
        if not bool(current.get("cancel_at_period_end")):
            raise billing.BillingReconciliationError(
                "Stripe did not schedule the subscription cancellation"
            )
        event = {
            "id": f"self-service-cancel-{uuid4().hex}",
            "type": "customer.subscription.updated",
            "created": int(datetime.now(timezone.utc).timestamp()),
            "livemode": settings.stripe_mode == "live",
        }
        await billing.apply_subscription_state(session, event, current)
        if item.status not in billing.ENTITLED_STATUSES or not item.cancel_at_period_end:
            raise billing.BillingReconciliationError(
                "Stripe cancellation did not preserve the current paid period"
            )
        session.add(PlatformAuditEvent(
            actor_id=user.id,
            event_type="organization.subscription_cancellation_scheduled",
            entity_type="organization",
            entity_id=organization.id,
            data={
                "mode": settings.stripe_mode,
                "plan_key": item.plan_key,
                "deployment_type": item.deployment_type,
                "current_period_end": (
                    aware(item.current_period_end).isoformat()
                    if item.current_period_end else None
                ),
            },
        ))
        await session.commit()
        await session.refresh(organization)
        await session.refresh(item)
        balance = await session.scalar(select(CreditBalance).where(
            CreditBalance.organization_id == organization.id,
        ))
        return await billing_state(session, organization, item, balance)
    except (stripe.StripeError, billing.BillingReconciliationError) as exc:
        await session.rollback()
        logger.exception(
            "Stripe subscription cancellation failed: organization_id=%s",
            organization.id,
        )
        raise HTTPException(
            status_code=502,
            detail={"code": "stripe_subscription_cancellation_failed"},
        ) from exc


@router.post("/billing/webhooks/stripe")
async def stripe_webhook(
    request: Request,
    stripe_signature: str = Header(default="", alias="Stripe-Signature"),
    session: AsyncSession = Depends(get_session),
) -> dict:
    payload = await request.body()
    event = billing.construct_webhook_event(payload, stripe_signature)
    return await billing.process_webhook(session, event, payload)


@legacy_router.post("/api/billing/stripe/webhook/", include_in_schema=False)
async def legacy_stripe_webhook(
    request: Request,
    stripe_signature: str = Header(default="", alias="Stripe-Signature"),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """Preserve the webhook URL registered by the legacy Costruct service."""
    return await stripe_webhook(request, stripe_signature, session)


@router.post("/admin/organizations/{organization_id}/billing/reconcile")
async def reconcile_organization_billing(
    organization_id: UUID,
    session: AsyncSession = Depends(get_session),
    admin: User = Depends(require_platform_admin),
) -> dict:
    organization = await session.get(Organization, organization_id)
    item = await session.scalar(select(OrganizationSubscription).where(
        OrganizationSubscription.organization_id == organization_id,
        OrganizationSubscription.mode == settings.stripe_mode,
    ))
    if not organization or not item or not item.stripe_subscription_id:
        raise HTTPException(status_code=404, detail="Stripe subscription not found")
    billing.require_stripe_configuration()
    try:
        current = await billing.retrieve_subscription(item.stripe_subscription_id)
        event = {
            "id": f"manual-{uuid4().hex}",
            "type": "customer.subscription.updated",
            "created": int(datetime.now(timezone.utc).timestamp()),
            "livemode": settings.stripe_mode == "live",
        }
        await billing.apply_subscription_state(session, event, current)
        session.add(PlatformAuditEvent(
            actor_id=admin.id,
            event_type="platform.billing_reconciled",
            entity_type="organization",
            entity_id=organization.id,
            data={"mode": settings.stripe_mode},
        ))
        await session.commit()
        await session.refresh(organization)
        await session.refresh(item)
        balance = await session.scalar(select(CreditBalance).where(CreditBalance.organization_id == organization.id))
        return await billing_state(session, organization, item, balance)
    except (stripe.StripeError, billing.BillingReconciliationError) as exc:
        await session.rollback()
        raise HTTPException(status_code=502, detail={"code": "billing_reconciliation_failed"}) from exc
