"""Idempotently build the searchable subject index for historical versions."""

from __future__ import annotations

import argparse
import asyncio
import json
from uuid import UUID

from sqlalchemy import select

from app.database import SessionLocal
from app.models import Project
from app.version_governance import ensure_project_version_index


def arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-id", type=UUID, default=None)
    parser.add_argument("--apply", action="store_true", help="Commit the new index rows; otherwise roll back after reporting.")
    return parser.parse_args()


async def run(options: argparse.Namespace) -> int:
    async with SessionLocal() as session:
        project_ids = [options.project_id] if options.project_id else list(await session.scalars(select(Project.id).where(Project.deleted_at.is_(None))))
        indexed = 0
        for project_id in project_ids:
            indexed += await ensure_project_version_index(session, project_id)
            if options.apply:
                await session.commit()
        if not options.apply:
            await session.rollback()
    print(json.dumps({"mode": "applied" if options.apply else "dry_run", "projects": len(project_ids), "subjects_indexed": indexed}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run(arguments())))
