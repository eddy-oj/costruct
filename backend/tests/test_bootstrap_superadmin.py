import pytest
from sqlalchemy import select

from app.bootstrap_superadmin import grant_platform_admin
from app.database import SessionLocal
from app.models import User
from app.security import hash_password


async def test_bootstrap_grants_admin_access_without_demoting_existing_admin():
    async with SessionLocal() as session:
        previous = User(
            email="previous@example.com",
            display_name="Previous Admin",
            password_hash=hash_password("previous-password"),
            is_platform_admin=True,
        )
        target = User(
            email="target@example.com",
            display_name="Target Admin",
            password_hash=hash_password("target-password"),
        )
        session.add_all([previous, target])
        await session.commit()
        target_id = target.id

    assigned = await grant_platform_admin(" TARGET@example.com ")
    assert assigned.id == target_id
    async with SessionLocal() as session:
        users = list(await session.scalars(select(User).order_by(User.email)))
    assert [(user.email, user.is_platform_admin) for user in users] == [
        ("previous@example.com", True),
        ("target@example.com", True),
    ]


async def test_bootstrap_refuses_to_create_a_missing_user():
    with pytest.raises(ValueError, match="No existing account"):
        await grant_platform_admin("missing@example.com")
