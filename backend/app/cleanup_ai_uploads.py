from __future__ import annotations

import asyncio
from datetime import datetime, timezone

from sqlalchemy import delete

from .database import SessionLocal
from .models import AIContextUpload


async def cleanup_expired_ai_uploads() -> int:
    async with SessionLocal() as session:
        result = await session.execute(delete(AIContextUpload).where(
            AIContextUpload.expires_at <= datetime.now(timezone.utc),
        ))
        await session.commit()
        return int(result.rowcount or 0)


def main() -> None:
    removed = asyncio.run(cleanup_expired_ai_uploads())
    print(f"Removed {removed} expired AI context upload{'s' if removed != 1 else ''}.")


if __name__ == "__main__":
    main()
