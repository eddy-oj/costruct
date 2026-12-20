from __future__ import annotations

import asyncio
import multiprocessing
import os
from uuid import UUID, uuid4

import pytest

from app.websocket_manager import PostgresFanout


def publish_from_separate_process(database_url: str, project_id: str, event: dict) -> None:
    os.environ["DATABASE_URL"] = database_url

    async def publish() -> None:
        # Import after setting the process-local environment so SQLAlchemy owns
        # a fresh pool and event loop in this process.
        from app.websocket_manager import PostgresFanout, ProjectConnectionManager

        manager = ProjectConnectionManager(PostgresFanout(database_url))
        await manager.broadcast(UUID(project_id), event)

    asyncio.run(publish())


@pytest.mark.skipif(
    not os.environ.get("COSTRUCT_TEST_DATABASE_URL"),
    reason="requires the guarded PostgreSQL integration database",
)
async def test_postgres_fanout_crosses_a_real_process_boundary() -> None:
    database_url = os.environ["COSTRUCT_TEST_DATABASE_URL"]
    project_id = uuid4()
    received: list[tuple[UUID, dict]] = []
    delivered = asyncio.Event()
    receiver = PostgresFanout(database_url)

    async def handle(remote_project_id: UUID, event: dict) -> None:
        received.append((remote_project_id, event))
        delivered.set()

    await receiver.start(handle)
    try:
        for _ in range(100):
            if receiver.status == "healthy":
                break
            await asyncio.sleep(0.05)
        assert receiver.status == "healthy"

        event = {
            "type": "board.updated",
            "projectId": str(project_id),
            "projectSequence": 41,
            "actorId": str(uuid4()),
        }
        process = multiprocessing.get_context("spawn").Process(
            target=publish_from_separate_process,
            args=(database_url, str(project_id), event),
        )
        process.start()
        await asyncio.to_thread(process.join, 10)
        assert process.exitcode == 0
        await asyncio.wait_for(delivered.wait(), timeout=10)

        assert received == [(project_id, {**event, "source": "user"})]
    finally:
        await receiver.close()
