from __future__ import annotations

"""Atomic compare-and-swap helpers for mutable board authority."""

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from .models import Board


@dataclass(frozen=True, slots=True)
class BoardRevisionConflict(RuntimeError):
    expected_revision: int
    current_revision: int | None

    def __str__(self) -> str:
        if self.current_revision is None:
            return "The board does not exist"
        return (
            f"The board revision changed: expected {self.expected_revision}, "
            f"current revision is {self.current_revision}"
        )


async def claim_board_revision(
    session: AsyncSession,
    *,
    board_id: UUID,
    expected_revision: int,
    project_id: UUID | None = None,
    include_deleted: bool = False,
) -> Board:
    """Atomically advance exactly one live board revision.

    Callers perform all governed writes in the same transaction.  A rollback
    therefore releases the claim together with every dependent mutation.
    """

    predicates = [Board.id == board_id, Board.revision == expected_revision]
    if not include_deleted:
        predicates.append(Board.deleted_at.is_(None))
    if project_id is not None:
        predicates.append(Board.project_id == project_id)
    claimed = await session.scalar(
        update(Board)
        .where(*predicates)
        .values(revision=Board.revision + 1)
        .returning(Board.revision)
        .execution_options(synchronize_session="fetch")
    )
    if claimed is None:
        current = await session.scalar(
            select(Board.revision).where(
                Board.id == board_id,
                *((Board.deleted_at.is_(None),) if not include_deleted else ()),
                *(
                    (Board.project_id == project_id,)
                    if project_id is not None
                    else ()
                ),
            )
        )
        raise BoardRevisionConflict(
            expected_revision=expected_revision,
            current_revision=int(current) if current is not None else None,
        )
    board = await session.scalar(
        select(Board)
        .where(Board.id == board_id)
        .execution_options(populate_existing=True)
    )
    if board is None:  # pragma: no cover - same-statement invariant
        raise BoardRevisionConflict(
            expected_revision=expected_revision,
            current_revision=None,
        )
    if board.revision != int(claimed):  # pragma: no cover - identity-map invariant
        raise RuntimeError("The claimed board revision was not refreshed")
    return board


__all__ = ("BoardRevisionConflict", "claim_board_revision")
