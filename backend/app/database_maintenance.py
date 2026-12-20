from __future__ import annotations

import argparse
import asyncio
from typing import Any
from uuid import UUID

from sqlalchemy import func, select, text

from .database import SessionLocal, engine
from .models import Project, ProjectVersion, ProjectVersionArtifact
from .project_versions import compact_project_version_artifacts
from .scheduler import cleanup_operational_state


async def _project(project_ref: str) -> Project:
    async with SessionLocal() as session:
        try:
            project_id = UUID(project_ref)
        except ValueError:
            project_id = None
        statement = select(Project).where(
            Project.id == project_id if project_id else func.lower(Project.name) == project_ref.casefold(),
            Project.deleted_at.is_(None),
        )
        project = await session.scalar(statement)
        if project is None:
            raise ValueError(f"Project not found: {project_ref}")
        session.expunge(project)
        return project


async def _artifact_bytes(project_id: UUID) -> int:
    async with SessionLocal() as session:
        return int(await session.scalar(
            select(func.coalesce(func.sum(ProjectVersionArtifact.compressed_byte_count), 0))
            .join(ProjectVersion, ProjectVersion.id == ProjectVersionArtifact.version_id)
            .where(ProjectVersion.project_id == project_id)
        ) or 0)


async def maintain(*, project_ref: str, apply: bool, vacuum: bool) -> dict[str, Any]:
    project = await _project(project_ref)
    before = await _artifact_bytes(project.id)
    if not apply:
        return {
            "mode": "dry-run",
            "project_id": str(project.id),
            "project_name": project.name,
            "project_version_artifact_bytes": before,
        }

    cleanup = await cleanup_operational_state()
    async with SessionLocal() as session:
        compaction = await compact_project_version_artifacts(session, project.id)
        await session.commit()

    if vacuum:
        if engine.dialect.name != "sqlite":
            raise ValueError("The built-in VACUUM step is limited to local SQLite databases")
        async with engine.connect() as connection:
            autocommit = await connection.execution_options(isolation_level="AUTOCOMMIT")
            await autocommit.execute(text("VACUUM"))
    return {
        "mode": "applied",
        "project_id": str(project.id),
        "project_name": project.name,
        "cleanup": cleanup,
        "compaction": compaction,
        "vacuumed": vacuum,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Safely compact Costruct project storage")
    parser.add_argument("--project", required=True, help="Project name or id")
    parser.add_argument("--apply", action="store_true", help="Apply cleanup and lossless compaction")
    parser.add_argument("--vacuum", action="store_true", help="Reclaim SQLite pages after applying")
    args = parser.parse_args()
    if args.vacuum and not args.apply:
        parser.error("--vacuum requires --apply")
    print(asyncio.run(maintain(project_ref=args.project, apply=args.apply, vacuum=args.vacuum)))


if __name__ == "__main__":
    main()
