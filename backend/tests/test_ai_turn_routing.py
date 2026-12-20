from __future__ import annotations

import pytest

from app.ai_orchestration.turn_routing import (
    TurnRouteDecision,
    deterministic_turn_gate,
    enforce_turn_route,
    router_failure_fallback,
    safe_read_only_fallback,
)


PREVIOUS_BPMN = {
    "previous_request": "Create a pizza refund BPMN process",
    "previous_domain": "bpmn",
    "previous_operation": "create_bpmn_process_v2",
    "applied_artifact": {"domain": "bpmn", "id": "process-1", "name": "Pizza refunds"},
    "anything_changed": True,
    "validation_codes": ["BPMN_VALIDATION_FAILED"],
}


@pytest.mark.parametrize(
    ("message", "relation", "reason_code"),
    [
        ("What do you mean?", "explain_failure", "EXPLAIN_PREVIOUS_FAILURE"),
        ("Where was it created?", "locate_result", "LOCATE_PREVIOUS_RESULT"),
        ("Did it work?", "follow_up", "CHECK_PREVIOUS_OUTCOME"),
    ],
)
def test_obvious_follow_up_questions_are_deterministic_read_only(
    message: str,
    relation: str,
    reason_code: str,
):
    decision = deterministic_turn_gate(message, mode="agent", previous=PREVIOUS_BPMN)

    assert decision is not None
    assert decision.action == "answer"
    assert decision.relation == relation
    assert decision.domains == ()
    assert decision.confidence == 1.0
    assert decision.reason_code == reason_code


@pytest.mark.parametrize(
    "message",
    [
        "whats on the board",
        "What's on this board?",
        "what is on the current board",
    ],
)
def test_board_content_questions_are_deterministic_read_only(message: str):
    decision = deterministic_turn_gate(message, mode="agent", previous={})

    assert decision == TurnRouteDecision(
        action="answer",
        relation="new_request",
        domains=(),
        target_source="current_board",
        confidence=1.0,
        reason_code="OBVIOUS_QUESTION",
    )


def test_explicit_bpmn_creation_routes_without_a_model_call():
    decision = deterministic_turn_gate(
        "Create a BPMN process for pizza refunds",
        mode="agent",
        previous={},
    )

    assert decision == TurnRouteDecision(
        action="mutate",
        relation="new_request",
        domains=("bpmn",),
        target_source="current_board",
        confidence=1.0,
        reason_code="EXPLICIT_DOMAIN_MUTATION",
    )


def test_board_folder_organization_routes_to_agent_without_model_classification():
    decision = deterministic_turn_gate(
        "can you place the boards in to folders please",
        mode="agent",
        previous={},
    )

    assert decision == TurnRouteDecision(
        action="mutate",
        relation="new_request",
        domains=("generic_canvas",),
        target_source="current_board",
        confidence=1.0,
        reason_code="EXPLICIT_DOMAIN_MUTATION",
    )


@pytest.mark.parametrize(
    "message",
    [
        "can you organise the items in the explorer in to a folder heiarchy please",
        "can you organise the itmems in the explorer in to folder hiearchy please",
        "Please group the reusable items shown in Project Explorer into sensible nested folders.",
        "Sort the Explorer items into folders based on their names and purpose.",
        "Categorise the folders around the model objects in Project Explorer.",
    ],
)
def test_item_folder_organization_routes_to_agent_without_model_classification(message: str):
    decision = deterministic_turn_gate(message, mode="agent", previous={})

    assert decision == TurnRouteDecision(
        action="mutate",
        relation="new_request",
        domains=("generic_canvas",),
        target_source="current_board",
        confidence=1.0,
        reason_code="EXPLICIT_DOMAIN_MUTATION",
    )


@pytest.mark.parametrize(
    "message",
    [
        "What items are in the Explorer folders?",
        "How are reusable items grouped into folders in Project Explorer?",
    ],
)
def test_item_folder_questions_remain_read_only(message: str):
    decision = deterministic_turn_gate(message, mode="agent", previous={})

    assert decision is not None
    assert decision.action == "answer"
    assert decision.domains == ("generic_canvas",)


def test_item_folder_typo_still_honors_plan_mode():
    decision = deterministic_turn_gate(
        "can you organise the itmems in the explorer in to folder hiearchy please",
        mode="plan",
        previous={},
    )

    assert decision is not None
    assert decision.action == "plan"
    assert decision.domains == ("generic_canvas",)

def test_accepted_plan_implementation_is_left_for_the_grounded_worker_handoff():
    decision = deterministic_turn_gate(
        "Implement the accepted plan.",
        mode="agent",
        previous=PREVIOUS_BPMN,
    )

    assert decision is None


def test_document_is_selected_only_for_an_explicit_document_artifact():
    question = deterministic_turn_gate("Why did the BPMN fail?", mode="agent", previous=PREVIOUS_BPMN)
    document = deterministic_turn_gate("Document why it failed", mode="agent", previous=PREVIOUS_BPMN)

    assert question is not None and question.action == "answer" and "docs" not in question.domains
    assert document is not None
    assert document.action == "mutate"
    assert document.domains == ("docs",)
    assert document.reason_code == "EXPLICIT_DOCUMENT_ARTIFACT"


def test_appearance_follow_up_returns_honest_capability_boundary():
    decision = deterministic_turn_gate(
        "Make the edge labels white",
        mode="agent",
        previous=PREVIOUS_BPMN,
    )

    assert decision is not None
    assert decision.action == "answer"
    assert decision.relation == "repair"
    assert decision.target_source == "previous_artifact"
    assert decision.reason_code == "UNSUPPORTED_APPEARANCE_MUTATION"


@pytest.mark.parametrize("mode,expected", [("advisor", "answer"), ("plan", "plan")])
def test_mode_matrix_prevents_explicit_change_in_read_only_modes(mode: str, expected: str):
    decision = deterministic_turn_gate(
        "Create a BPMN process",
        mode=mode,
        previous={},
    )

    assert decision is not None
    assert decision.action == expected


@pytest.mark.parametrize("reason", ["ROUTER_UNAVAILABLE", "MODEL_MALFORMED", "MODEL_LOW_CONFIDENCE"])
def test_router_failures_fall_back_to_non_mutating_clarification(reason: str):
    assert safe_read_only_fallback(reason).action == "clarify"


@pytest.mark.parametrize("reason", ["ROUTER_UNAVAILABLE", "MODEL_MALFORMED"])
def test_plan_mode_router_failure_stays_in_plan_mode(reason: str):
    decision = router_failure_fallback(
        reason,
        mode="plan",
        message="Help me organise this project",
        previous={},
    )

    assert decision.action == "plan"
    assert decision.reason_code == reason


def test_plan_mode_keeps_an_unclassified_change_request_as_a_plan():
    decision = deterministic_turn_gate(
        "Organise this more clearly please",
        mode="plan",
        previous={},
    )

    assert decision is not None
    assert decision.action == "plan"
    assert decision.reason_code == "PLAN_MODE_CHANGE_REQUEST"


def test_model_mutation_requires_confidence_and_resolved_target():
    low = TurnRouteDecision(
        "mutate", "repair", ("bpmn",), "previous_artifact", 0.79, "MODEL_CLASSIFICATION"
    )
    unresolved = TurnRouteDecision(
        "mutate", "repair", ("bpmn",), "previous_artifact", 0.95, "MODEL_CLASSIFICATION"
    )

    low_result = enforce_turn_route(
        low,
        mode="agent",
        target_resolvable=True,
        document_explicit=False,
    )
    assert low_result.action == "answer"
    assert low_result.reason_code == "MODEL_LOW_CONFIDENCE"
    resolved = enforce_turn_route(
        unresolved,
        mode="agent",
        target_resolvable=False,
        document_explicit=False,
    )
    assert resolved.action == "clarify"
    assert resolved.reason_code == "MUTATION_TARGET_UNRESOLVED"


def test_model_cannot_select_docs_without_explicit_document_request():
    decision = TurnRouteDecision(
        "mutate", "new_request", ("docs",), "explicit", 0.99, "MODEL_CLASSIFICATION"
    )

    enforced = enforce_turn_route(
        decision,
        mode="agent",
        target_resolvable=True,
        document_explicit=False,
    )

    assert enforced.action == "answer"
    assert enforced.domains == ()
    assert enforced.reason_code == "DOCS_NOT_EXPLICIT"


def test_malformed_structured_route_is_rejected_without_repair():
    with pytest.raises(ValueError):
        TurnRouteDecision.from_dict({
            "action": "mutate",
            "relation": "new_request",
            "domains": ["not-a-domain"],
            "target_source": "explicit",
            "confidence": 0.99,
            "reason_code": "MODEL_CLASSIFICATION",
        })
