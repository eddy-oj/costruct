from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from ..database import get_session
from ..product_catalog import public_credit_pack_catalog, public_plan_catalog

router = APIRouter(prefix="/public", tags=["public product"])


@router.get("/plans")
async def get_public_plans(session: AsyncSession = Depends(get_session)) -> list[dict]:
    return await public_plan_catalog(session)


@router.get("/credit-packs")
async def get_public_credit_packs(session: AsyncSession = Depends(get_session)) -> list[dict]:
    return await public_credit_pack_catalog(session)
