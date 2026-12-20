import asyncio
from uuid import UUID

from httpx import AsyncClient

from app.database import SessionLocal
from app.models import ProjectEventSequence


async def test_first_concurrent_project_events_allocate_one_monotonic_sequence(
    client: AsyncClient,
    auth: dict[str, str],
) -> None:
    project_response = await client.post(
        "/api/v1/projects",
        headers=auth,
        json={"name": "Concurrent events", "description": ""},
    )
    assert project_response.status_code == 201, project_response.text
    project_id = project_response.json()["id"]

    responses = await asyncio.gather(*(
        client.post(
            "/api/v1/boards",
            headers=auth,
            json={"project_id": project_id, "name": f"Concurrent board {index}"},
        )
        for index in range(4)
    ))
    assert [response.status_code for response in responses] == [201, 201, 201, 201]

    async with SessionLocal() as session:
        sequence = await session.get(ProjectEventSequence, UUID(project_id))
        assert sequence is not None
        assert sequence.sequence == 4
