from __future__ import annotations

import os
from pathlib import Path

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from datetime import datetime, timezone
from uuid import UUID

TEST_DATABASE = Path(__file__).parent / "test_costruct2.sqlite"
EXTERNAL_TEST_DATABASE = os.environ.get("COSTRUCT_TEST_DATABASE_URL")
if EXTERNAL_TEST_DATABASE and os.environ.get("COSTRUCT_TEST_DATABASE_CONFIRM") != "reset-test-database":
    raise RuntimeError(
        "COSTRUCT_TEST_DATABASE_CONFIRM=reset-test-database is required because tests drop all application tables"
    )
os.environ["DATABASE_URL"] = EXTERNAL_TEST_DATABASE or f"sqlite+aiosqlite:///{TEST_DATABASE}"
os.environ["JWT_SECRET"] = "test-secret-with-sufficient-entropy"

from app.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.mcp_server import mcp_asgi_app  # noqa: E402
from app.models import RefreshSession, User  # noqa: E402
from app.security import create_access_token  # noqa: E402
from sqlalchemy import select  # noqa: E402


_local_schema_initialized = False


@pytest_asyncio.fixture(autouse=True)
async def reset_database():
    global _local_schema_initialized
    if EXTERNAL_TEST_DATABASE is None:
        if not _local_schema_initialized:
            # No application connection exists at the start of a pytest
            # process, so this one-time recreation is safe and gives metadata
            # changes a clean schema.
            await engine.dispose()
            for sqlite_path in (
                TEST_DATABASE,
                Path(f"{TEST_DATABASE}-journal"),
                Path(f"{TEST_DATABASE}-wal"),
                Path(f"{TEST_DATABASE}-shm"),
            ):
                sqlite_path.unlink(missing_ok=True)
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            _local_schema_initialized = True
        else:
            # Repeated drop/create cycles are unreliable for SQLite schemas
            # with self-references and rich FK graphs. Clear only row data and
            # restore FK enforcement before handing control to the test.
            async with engine.connect() as connection:
                await connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
                try:
                    for table in reversed(Base.metadata.sorted_tables):
                        await connection.execute(table.delete())
                    await connection.commit()
                except Exception:
                    await connection.rollback()
                    raise
                finally:
                    await connection.exec_driver_sql("PRAGMA foreign_keys=ON")
                foreign_keys_enabled = (
                    await connection.exec_driver_sql("PRAGMA foreign_keys")
                ).scalar_one()
                if foreign_keys_enabled != 1:
                    raise RuntimeError("SQLite foreign-key enforcement was not restored")
        yield
        await mcp_asgi_app.close()
        return

    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.drop_all)
        await connection.run_sync(Base.metadata.create_all)
    yield
    await mcp_asgi_app.close()


@pytest_asyncio.fixture
async def client():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as value:
        yield value


@pytest_asyncio.fixture
async def auth(client: AsyncClient) -> dict[str, str]:
    response = await client.post("/api/v1/auth/register", json={
        "email": "planner@example.com",
        "password": "strong-test-password",
        "display_name": "Test Planner",
    })
    assert response.status_code == 201, response.text
    user_id = UUID(response.json()["user"]["id"])
    verified_at = datetime.now(timezone.utc)
    async with SessionLocal() as session:
        user = await session.get(User, user_id)
        assert user is not None
        # The shared planner fixture represents a security-enrolled account so
        # tests that later grant platform-admin status remain MFA-authenticated.
        # Dedicated MFA tests create their own unenrolled users.
        user.mfa_secret_encrypted = "fixture-enrolled-mfa-secret"
        user.mfa_enabled_at = verified_at
        refresh = await session.scalar(select(RefreshSession).where(
            RefreshSession.user_id == user_id,
            RefreshSession.revoked_at.is_(None),
        ))
        assert refresh is not None
        refresh.mfa_verified_at = verified_at
        await session.commit()
    return {"Authorization": f"Bearer {create_access_token(user_id, mfa_verified_at=verified_at)}"}
