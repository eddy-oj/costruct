from app.ai_orchestration.board_targeting import resolve_board_target


BOARDS = [
    {"id": "board-a", "name": "Operations", "revision": 4},
    {"id": "board-b", "name": "New Board", "revision": 0},
]


def resolve(content: str, *, current=BOARDS[1], previous=BOARDS[0], provenance=None, selected=False):
    return resolve_board_target(
        content,
        current_board=current,
        previous_board=previous,
        boards=BOARDS,
        provenance_board=provenance,
        has_current_selection=selected,
    )


def test_generic_creation_defaults_to_current_viewed_board():
    target = resolve("Create an organisational chart for a pizza shop")
    assert target.kind == "current_board"
    assert target.board_id == "board-b"
    assert target.previous_board_id == "board-a"


def test_new_chart_does_not_mean_new_board():
    target = resolve("Create a new organisation chart for the pizza shop")
    assert target.kind == "current_board"
    assert target.board_id == "board-b"


def test_explicit_new_board_is_distinct_from_current_board():
    target = resolve("Create this on a new board called Pizza Shop and show all reporting lines")
    assert target.kind == "new_board"
    assert target.board_name == "Pizza Shop"


def test_explicit_existing_board_name_wins_over_current_view():
    target = resolve("Create the chart on the board called Operations")
    assert target.kind == "existing_board"
    assert target.board_id == "board-a"


def test_provenance_backed_continuation_follows_existing_content():
    target = resolve("Extend that chart with a delivery manager", provenance=BOARDS[0])
    assert target.kind == "existing_board"
    assert target.board_id == "board-a"
    assert "successful_change_provenance" in target.evidence


def test_ambiguous_other_board_requires_input():
    target = resolve("Put this on a different board")
    assert target.kind == "needs_input"


def test_clarification_response_can_select_previous_board():
    target = resolve(
        "Clarification response\n\nQuestion: Where should I place this content?\n\n"
        "Selected response: Previous board — Operations\nContinue on the earlier board."
    )
    assert target.kind == "existing_board"
    assert target.board_id == "board-a"
