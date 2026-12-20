from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from .models import Project, ProjectEventSequence


async def next_project_sequence(session: AsyncSession, project_id: UUID) -> int:
    # Project is the common serialization boundary for every versioned content
    # writer and immutable snapshot. Lock it before the sequence row so Agent,
    # Goal, MCP, board, document, and BPMN mutations all share one order.
    project_exists = await session.scalar(
        select(Project.id).where(Project.id == project_id).with_for_update()
    )
    if project_exists is None:
        raise RuntimeError("Project event sequence cannot be allocated for a missing project")
    dialect = session.get_bind().dialect.name
    if dialect in {"postgresql", "sqlite"}:
        insert = postgresql_insert if dialect == "postgresql" else sqlite_insert
        statement = (
            insert(ProjectEventSequence)
            .values(project_id=project_id, sequence=1)
            .on_conflict_do_update(
                index_elements=[ProjectEventSequence.project_id],
                set_={"sequence": ProjectEventSequence.sequence + 1},
            )
            .returning(ProjectEventSequence.sequence)
        )
        sequence = await session.scalar(statement)
        if sequence is None:
            raise RuntimeError("Project event sequence allocation returned no value")
        return int(sequence)

    record = await session.get(ProjectEventSequence, project_id, with_for_update=True)
    if record is None:
        record = ProjectEventSequence(project_id=project_id, sequence=1)
        session.add(record)
        await session.flush()
        return 1
    record.sequence += 1
    await session.flush()
    return record.sequence
