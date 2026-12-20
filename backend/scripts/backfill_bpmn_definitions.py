"""Explicit, idempotent rollout command for legacy BPMN definitions.

The command never edits canvas rows. It reconstructs canonical definitions from
the current persisted geometry, records repair findings, and defaults to a
transactional dry run. Use ``--apply`` plus the confirmation environment value
for the intentional database write.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from uuid import UUID

from app.bpmn import backfill_bpmn_definitions
from app.database import SessionLocal


CONFIRMATION_ENV = "BPMN_BACKFILL_CONFIRM"
CONFIRMATION_VALUE = "scan-and-backfill-canonical-bpmn"


def arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--project-id",
        type=UUID,
        default=None,
        help="Limit the scan to one project UUID; the default scans every project.",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Commit canonical definitions and repair markers. Without this flag the transaction rolls back.",
    )
    return parser.parse_args()


async def run(options: argparse.Namespace) -> int:
    if options.apply and os.environ.get(CONFIRMATION_ENV) != CONFIRMATION_VALUE:
        raise RuntimeError(
            f"Applying the rollout requires {CONFIRMATION_ENV}={CONFIRMATION_VALUE}"
        )
    async with SessionLocal() as session:
        result = await backfill_bpmn_definitions(
            session,
            project_id=options.project_id,
        )
        if options.apply:
            await session.commit()
        else:
            await session.rollback()
    payload = result.model_dump(mode="json")
    payload["mode"] = "applied" if options.apply else "dry_run"
    print(json.dumps(payload, sort_keys=True, separators=(",", ":")))
    return 0 if result.repair_required == 0 else 2


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run(arguments())))
