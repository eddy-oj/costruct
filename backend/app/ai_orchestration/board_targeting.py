from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

from .types import BoardTargetDecision


_BOARD_WORD = r"(?:board|page|canvas)"
_NEW_BOARD = re.compile(
    rf"\b(?:new|separate|dedicated|another)\s+{_BOARD_WORD}\b|"
    rf"\b{_BOARD_WORD}\s+(?:called|named)\b",
    re.IGNORECASE,
)
_AMBIGUOUS_OTHER_BOARD = re.compile(
    rf"\b(?:other|different)\s+{_BOARD_WORD}\b",
    re.IGNORECASE,
)
_CURRENT_BOARD = re.compile(
    rf"\b(?:here|on\s+this\s+{_BOARD_WORD}|in\s+this\s+{_BOARD_WORD}|"
    rf"on\s+the\s+current\s+{_BOARD_WORD}|in\s+the\s+current\s+{_BOARD_WORD})\b",
    re.IGNORECASE,
)
_CONTINUATION = re.compile(
    r"\b(?:continue|extend|update|edit|modify|revise|amend|fix|rename|remove|delete|"
    r"add\s+to|build\s+on|carry\s+on|that\s+(?:chart|diagram|process|timeline|schema)|"
    r"the\s+(?:previous|earlier|existing|same)\s+(?:chart|diagram|process|timeline|schema)|"
    r"implement\s+the\s+accepted\s+plan)\b",
    re.IGNORECASE,
)
_NEW_BOARD_NAME = re.compile(
    rf"\b(?:new|separate|dedicated|another)?\s*{_BOARD_WORD}\s+(?:called|named)\s+"
    r"[\"']?([^\"'.,;!?\n]{1,200})",
    re.IGNORECASE,
)


def _board_value(board: dict[str, Any] | None, key: str) -> str:
    return str((board or {}).get(key) or "").strip()


def _explicit_existing_matches(content: str, boards: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    matches: list[dict[str, Any]] = []
    for board in boards:
        name = _board_value(board, "name")
        if not name:
            continue
        escaped = re.escape(name)
        patterns = (
            rf"\b(?:on|in|onto|inside|to)\s+(?:the\s+)?{_BOARD_WORD}\s+(?:called\s+|named\s+)?[\"']?{escaped}(?:[\"']|\b)",
            rf"[\"']?{escaped}[\"']?\s+{_BOARD_WORD}\b",
        )
        if any(re.search(pattern, content, re.IGNORECASE) for pattern in patterns):
            matches.append(board)
    return matches


def _new_board_name(content: str) -> str:
    match = _NEW_BOARD_NAME.search(content)
    if not match:
        return "New board"
    name = match.group(1).strip().strip('"\'')
    # Stop before common request verbs so "board called X and create..." does
    # not accidentally turn the full instruction into a board name.
    name = re.split(r"\s+\b(?:and|then|with|containing|showing)\b\s+", name, maxsplit=1, flags=re.I)[0]
    return name[:200] or "New board"


def resolve_board_target(
    content: str,
    *,
    current_board: dict[str, Any] | None,
    previous_board: dict[str, Any] | None,
    boards: Sequence[dict[str, Any]],
    provenance_board: dict[str, Any] | None = None,
    has_current_selection: bool = False,
) -> BoardTargetDecision:
    """Resolve board destination deterministically and fail closed on real ambiguity.

    The visible board is a default, not a hard destination. Explicit location
    language wins, followed by provenance-backed continuation, then the current
    view. A generic request to create a *new chart* never implies a new board.
    """
    text = content.strip()
    previous_id = _board_value(previous_board, "id") or None
    previous_name = _board_value(previous_board, "name")

    selected_response = re.search(r"Selected response:\s*([^\n]+)", text, re.I)
    selected_label = selected_response.group(1).strip().lower() if selected_response else ""
    if selected_label.startswith("current board"):
        return BoardTargetDecision(
            kind="current_board",
            board_id=_board_value(current_board, "id") or None,
            board_name=_board_value(current_board, "name"),
            previous_board_id=previous_id,
            previous_board_name=previous_name,
            reason="The user selected the current board in a destination clarification.",
            evidence=("clarification_current_board",),
        )
    if selected_label.startswith("new separate board"):
        return BoardTargetDecision(
            kind="new_board",
            board_name="New board",
            previous_board_id=previous_id,
            previous_board_name=previous_name,
            reason="The user selected a new separate board in a destination clarification.",
            evidence=("clarification_new_board",),
        )
    if selected_label.startswith("previous board") and previous_board:
        return BoardTargetDecision(
            kind="existing_board",
            board_id=previous_id,
            board_name=previous_name,
            previous_board_id=previous_id,
            previous_board_name=previous_name,
            reason="The user selected the previous board in a destination clarification.",
            evidence=("clarification_previous_board",),
        )

    explicit_matches = _explicit_existing_matches(text, boards)
    if len(explicit_matches) == 1:
        target = explicit_matches[0]
        current_id = _board_value(current_board, "id")
        target_id = _board_value(target, "id") or None
        return BoardTargetDecision(
            kind="current_board" if target_id == current_id else "existing_board",
            board_id=target_id,
            board_name=_board_value(target, "name"),
            previous_board_id=previous_id,
            previous_board_name=previous_name,
            reason="The user explicitly named an existing board.",
            evidence=("explicit_existing_board",),
        )
    if len(explicit_matches) > 1:
        return BoardTargetDecision(
            kind="needs_input",
            board_id=_board_value(current_board, "id") or None,
            board_name=_board_value(current_board, "name"),
            previous_board_id=previous_id,
            previous_board_name=previous_name,
            reason="The request matches more than one existing board.",
            evidence=("multiple_existing_board_matches",),
        )

    # "other/different board" describes a destination but not whether it
    # should be an existing board or a newly created one.
    if _AMBIGUOUS_OTHER_BOARD.search(text) and not re.search(rf"\bnew\s+{_BOARD_WORD}\b", text, re.I):
        return BoardTargetDecision(
            kind="needs_input",
            board_id=_board_value(current_board, "id") or None,
            board_name=_board_value(current_board, "name"),
            previous_board_id=previous_id,
            previous_board_name=previous_name,
            reason="The user requested another board without identifying an existing or new destination.",
            evidence=("ambiguous_other_board",),
        )

    if _NEW_BOARD.search(text):
        return BoardTargetDecision(
            kind="new_board",
            board_name=_new_board_name(text),
            previous_board_id=previous_id,
            previous_board_name=previous_name,
            reason="The user explicitly requested a new or separate board.",
            evidence=("explicit_new_board",),
        )

    if _CURRENT_BOARD.search(text):
        return BoardTargetDecision(
            kind="current_board",
            board_id=_board_value(current_board, "id") or None,
            board_name=_board_value(current_board, "name"),
            previous_board_id=previous_id,
            previous_board_name=previous_name,
            reason="The user explicitly referred to the current board.",
            evidence=("explicit_current_board",),
        )

    if _CONTINUATION.search(text) and provenance_board:
        target_id = _board_value(provenance_board, "id") or None
        current_id = _board_value(current_board, "id")
        return BoardTargetDecision(
            kind="current_board" if target_id == current_id else "existing_board",
            board_id=target_id,
            board_name=_board_value(provenance_board, "name"),
            previous_board_id=previous_id,
            previous_board_name=previous_name,
            reason="Continuation language refers to the most recent successfully changed board.",
            evidence=("continuation_language", "successful_change_provenance"),
        )

    return BoardTargetDecision(
        kind="current_board",
        board_id=_board_value(current_board, "id") or None,
        board_name=_board_value(current_board, "name"),
        previous_board_id=previous_id,
        previous_board_name=previous_name,
        reason=(
            "The current selection anchors the request to the viewed board."
            if has_current_selection
            else "No explicit or provenance-backed alternative destination was requested; use the viewed board."
        ),
        evidence=(("current_selection",) if has_current_selection else ("current_board_default",)),
    )


def board_target_instruction(decision: BoardTargetDecision, *, viewed_board: dict[str, Any] | None) -> str:
    viewed_id = _board_value(viewed_board, "id")
    viewed_name = _board_value(viewed_board, "name") or "Unknown board"
    if decision.kind == "needs_input":
        return (
            f"Board destination needs user input. The user is viewing {viewed_name} ({viewed_id}). "
            f"Do not produce a mutation. Reason: {decision.reason}"
        )
    if decision.kind == "new_board":
        target = f'a new board named "{decision.board_name or "New board"}"'
    else:
        target = f"{decision.board_name or 'Unknown board'} ({decision.board_id or ''})"
    transition = ""
    if decision.previous_board_id and decision.previous_board_id != viewed_id:
        transition = (
            f" The conversation was previously used while viewing {decision.previous_board_name or 'another board'} "
            f"({decision.previous_board_id})."
        )
    return (
        f"Board targeting: the user is currently viewing {viewed_name} ({viewed_id}); this is context, not an "
        f"unconditional destination. The resolved destination for this request is {target}. "
        f"Resolution reason: {decision.reason}{transition} Use the resolved destination for every board-scoped "
        "read and mutation; prior conversation turns must not silently override it."
    )
