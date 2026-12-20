from __future__ import annotations

import argparse
import asyncio

from sqlalchemy import func, select

from .database import SessionLocal
from .models import PlatformAuditEvent, User


async def grant_platform_admin(email: str) -> User:
    """Grant platform administration to an existing active account."""
    normalized_email = email.strip().casefold()
    if not normalized_email:
        raise ValueError("A super-admin email address is required")

    async with SessionLocal() as session:
        target = await session.scalar(
            select(User).where(func.lower(User.email) == normalized_email).with_for_update()
        )
        if target is None:
            raise ValueError(f"No existing account matches {normalized_email}")
        if not target.is_active:
            raise ValueError(f"The account {normalized_email} is suspended")

        target.is_platform_admin = True
        session.add(PlatformAuditEvent(
            actor_id=None,
            event_type="platform.admin_granted_by_operator",
            entity_type="user",
            entity_id=target.id,
            data={"after_user_id": str(target.id)},
        ))
        await session.commit()
        await session.refresh(target)
        return target


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Grant Costruct platform administration to an existing active account."
    )
    parser.add_argument("--email", required=True)
    parser.add_argument(
        "--confirm-grant",
        action="store_true",
        help="Required acknowledgement that this account will gain platform access.",
    )
    arguments = parser.parse_args()
    if not arguments.confirm_grant:
        parser.error("--confirm-grant is required")
    user = asyncio.run(grant_platform_admin(arguments.email))
    print(f"Platform administrator: {user.email}")


if __name__ == "__main__":
    main()
