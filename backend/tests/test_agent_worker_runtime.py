from __future__ import annotations

import gzip
import json
from typing import get_args

import httpx
import pytest

from app.agent_worker import (
    AgentApiClient,
    AgentApiError,
    AgentWorker,
    AnthropicMessagesProvider,
    LeaseLost,
    OpenAIResponsesProvider,
    PROPOSAL_OPERATIONS,
    ProviderExecutionError,
    ProviderResult,
)
from app.config import Settings
from app.schemas import AgentWorkerOperation


def test_provider_and_completion_operation_allowlists_are_identical() -> None:
    completion_operations = set(get_args(
        AgentWorkerOperation.model_fields["operation"].annotation
    ))
    assert set(PROPOSAL_OPERATIONS) == completion_operations
    assert {"delete_timeline", "delete_document"}.issubset(completion_operations)


def lease_payload() -> dict:
    return {
        "run": {
            "id": "11111111-1111-1111-1111-111111111111",
            "attempt": 1,
            "title": "Propose a target system",
            "instructions": "Review the catalogue and propose one reusable target system.",
            "credit_budget": 25,
        },
        "lease_token": "lease-token-with-more-than-thirty-two-characters",
        "project_context": {
            "project": {"id": "22222222-2222-2222-2222-222222222222", "name": "Target"},
            "boards": [{"id": "33333333-3333-3333-3333-333333333333", "name": "Architecture"}],
            "modelObjects": [],
        },
    }


async def test_openai_provider_polls_structured_response_and_reports_usage():
    requests: list[httpx.Request] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.method == "POST" and request.url.path == "/v1/responses":
            return httpx.Response(200, json={"id": "resp_test_1", "status": "in_progress"})
        if request.method == "GET" and request.url.path == "/v1/responses/resp_test_1":
            output = {
                "summary": "A target system should be reviewed.",
                "proposal": {
                    "operation": "create_model_object",
                    "summary": "Add target system",
                    "payload_json": json.dumps({
                        "name": "Target system", "object_type": "system", "metadata": {"stage": "target"},
                    }),
                },
            }
            return httpx.Response(200, json={
                "id": "resp_test_1",
                "status": "completed",
                "output": [{
                    "type": "message",
                    "content": [{"type": "output_text", "text": json.dumps(output)}],
                }],
                "usage": {
                    "input_tokens": 2200,
                    "output_tokens": 400,
                    "input_tokens_details": {"cached_tokens": 200},
                },
            })
        if request.method == "DELETE" and request.url.path == "/v1/responses/resp_test_1":
            return httpx.Response(200, json={"id": "resp_test_1", "deleted": True})
        return httpx.Response(404)

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="https://api.openai.com/v1"
    )
    provider = OpenAIResponsesProvider(
        "test-key", "gpt-5.6-luna", poll_seconds=0, client=client
    )
    heartbeats = []

    async def heartbeat(checkpoint, progress, message):
        heartbeats.append((checkpoint, progress, message))

    lease = lease_payload()
    lease["vision_attachments"] = [{
        "source_id": "upload:44444444-4444-4444-4444-444444444444",
        "filename": "diagram.png", "media_type": "image/png", "base64": "YWJj",
    }]
    result = await provider.execute(lease, heartbeat)
    await provider.acknowledge(result)
    await client.aclose()

    assert result.result == {
        "summary": "A target system should be reviewed.",
        "provider_response_id": "resp_test_1",
    }
    assert result.proposal == {
        "operation": "create_model_object",
        "summary": "Add target system",
        "payload": {"name": "Target system", "object_type": "system", "metadata": {"stage": "target"}},
        "idempotency_key": "openai-11111111-1111-1111-1111-111111111111-1",
    }
    assert result.usage_reports == [{
        "provider": "openai",
        "model_name": "gpt-5.6-luna",
        "provider_request_id": "resp_test_1",
        "input_tokens": 2200,
        "output_tokens": 400,
        "cached_input_tokens": 200,
    }]
    assert heartbeats[-1][0]["provider_response_id"] == "resp_test_1"
    submitted = json.loads(requests[0].content)
    assert submitted["background"] is True
    assert submitted["store"] is True
    assert submitted["reasoning"] == {"effort": "low"}
    assert submitted["text"]["verbosity"] == "low"
    assert submitted["text"]["format"]["strict"] is True
    assert submitted["metadata"]["costruct_agent_run_id"] == lease_payload()["run"]["id"]
    user_content = submitted["input"][1]["content"]
    assert user_content[0]["type"] == "input_text"
    assert user_content[1]["text"].startswith("Vision source [upload:")
    assert user_content[2] == {
        "type": "input_image", "image_url": "data:image/png;base64,YWJj", "detail": "auto",
    }
    assert requests[-1].method == "DELETE"


async def test_openai_provider_accepts_one_compressed_structured_response():
    output = {
        "summary": "Create the pizza shop refund process.",
        "proposal": {
            "operation": "create_bpmn_process_v2",
            "summary": "Create pizza shop refund process",
            "payload_json": json.dumps({
                "board_id": "33333333-3333-3333-3333-333333333333",
                "expected_board_revision": 0,
                "process": {
                    "key": "pizza-refund",
                    "name": "Pizza Shop Refund",
                    "nodes": [],
                    "flows": [],
                },
            }),
        },
    }
    provider_response = {
        "id": "resp_compressed_bpmn",
        "status": "completed",
        "output": [{
            "type": "message",
            "content": [{"type": "output_text", "text": json.dumps(output)}],
        }],
        "usage": {"input_tokens": 800, "output_tokens": 200},
    }

    async def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == "/v1/responses":
            return httpx.Response(
                200,
                content=gzip.compress(json.dumps(provider_response).encode()),
                headers={
                    "Content-Encoding": "gzip",
                    "Content-Type": "application/json",
                },
            )
        if request.method == "DELETE" and request.url.path == "/v1/responses/resp_compressed_bpmn":
            return httpx.Response(200, json={"id": "resp_compressed_bpmn", "deleted": True})
        return httpx.Response(404)

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="https://api.openai.com/v1"
    )
    provider = OpenAIResponsesProvider("test-key", "gpt-5.6-terra", client=client)
    lease = lease_payload()
    lease["run"].update({
        "title": "BPMN specialist",
        "instructions": "Create a pizza shop refund process and ask no questions.",
        "checkpoint": {"chat_mode": "agent", "specialist_domain": "bpmn"},
    })

    async def heartbeat(*_args):
        pass

    try:
        result = await provider.execute(lease, heartbeat)
        await provider.acknowledge(result)
    finally:
        await client.aclose()

    assert result.result == {
        "summary": "Create the pizza shop refund process.",
        "provider_response_id": "resp_compressed_bpmn",
    }
    assert result.proposal is not None
    assert result.proposal["operation"] == "create_bpmn_process_v2"
    assert result.usage_reports == [{
        "provider": "openai",
        "model_name": "gpt-5.6-terra",
        "provider_request_id": "resp_compressed_bpmn",
        "input_tokens": 800,
        "output_tokens": 200,
        "cached_input_tokens": 0,
    }]


async def test_openai_provider_counts_and_reuses_exact_prepared_request_before_dispatch():
    requests: list[httpx.Request] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.method == "POST" and request.url.path == "/v1/responses/input_tokens":
            return httpx.Response(200, json={
                "object": "response.input_tokens",
                "input_tokens": 321,
            })
        if request.method == "POST" and request.url.path == "/v1/responses":
            return httpx.Response(200, json={
                "id": "resp_bounded",
                "status": "completed",
                "output": [{
                    "type": "message",
                    "content": [{
                        "type": "output_text",
                        "text": json.dumps({"summary": "Bounded", "proposal": None}),
                    }],
                }],
                "usage": {"input_tokens": 321, "output_tokens": 12},
            })
        return httpx.Response(404)

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="https://api.openai.com/v1"
    )
    provider = OpenAIResponsesProvider("test-key", "gpt-5.6-luna", client=client)
    lease = lease_payload()
    reservation = await provider.prepare_admission(lease)

    async def heartbeat(*_args):
        pass

    result = await provider.execute(lease, heartbeat)
    assert reservation["input_tokens"] == 321
    assert reservation["max_output_tokens"] > 0
    assert result.usage_reports[0]["input_tokens"] == 321
    assert [request.url.path for request in requests] == [
        "/v1/responses/input_tokens",
        "/v1/responses",
    ]
    counted = json.loads(requests[0].content)
    created = json.loads(requests[1].content)
    assert counted == {
        key: created[key]
        for key in ("model", "input", "reasoning", "text")
        if key in created
    }
    assert created["max_output_tokens"] == reservation["max_output_tokens"]
    await client.aclose()


@pytest.mark.parametrize("provider_name", ["openai", "anthropic"])
async def test_completed_provider_response_without_usage_fails_closed(provider_name: str):
    async def handler(request: httpx.Request) -> httpx.Response:
        if provider_name == "openai":
            return httpx.Response(200, json={
                "id": "resp_missing_usage",
                "status": "completed",
                "output": [{
                    "type": "message",
                    "content": [{
                        "type": "output_text",
                        "text": json.dumps({"summary": "Done", "proposal": None}),
                    }],
                }],
            })
        return httpx.Response(200, json={
            "id": "msg_missing_usage",
            "model": "claude-sonnet-test",
            "stop_reason": "end_turn",
            "content": [{
                "type": "text",
                "text": json.dumps({"summary": "Done", "proposal": None}),
            }],
        })

    base_url = (
        "https://api.openai.com/v1"
        if provider_name == "openai" else "https://api.anthropic.com/v1"
    )
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url=base_url)
    provider = (
        OpenAIResponsesProvider("test-key", "gpt-test", client=client)
        if provider_name == "openai"
        else AnthropicMessagesProvider("test-key", "claude-sonnet-test", client=client)
    )

    async def heartbeat(*_args):
        pass

    with pytest.raises(ProviderExecutionError) as caught:
        await provider.execute(lease_payload(), heartbeat)
    assert caught.value.code == "provider_usage_missing"
    assert caught.value.retryable is False
    await client.aclose()


async def test_openai_provider_uses_the_model_selected_for_the_chat_run():
    submitted: list[dict] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == "/v1/responses":
            submitted.append(json.loads(request.content))
            return httpx.Response(200, json={
                "id": "resp_selected", "status": "completed",
                "output": [{"type": "message", "content": [{"type": "output_text", "text": json.dumps({"summary": "Done", "proposal": None})}]}],
                "usage": {"input_tokens": 10, "output_tokens": 5},
            })
        return httpx.Response(404)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="https://api.openai.com/v1")
    provider = OpenAIResponsesProvider("test-key", "gpt-5.6-luna", client=client)
    lease = lease_payload()
    lease["run"]["model_name"] = "gpt-5.6-sol"

    async def heartbeat(*_args):
        pass

    result = await provider.execute(lease, heartbeat)
    assert submitted[0]["model"] == "gpt-5.6-sol"
    assert result.usage_reports[0]["model_name"] == "gpt-5.6-sol"
    await client.aclose()


async def test_openai_provider_cancels_response_when_worker_lease_is_lost():
    cancelled = []

    async def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == "/v1/responses":
            return httpx.Response(200, json={"id": "resp_cancel", "status": "in_progress"})
        if request.method == "POST" and request.url.path == "/v1/responses/resp_cancel/cancel":
            cancelled.append(True)
            return httpx.Response(200, json={"id": "resp_cancel", "status": "cancelled"})
        return httpx.Response(404)

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="https://api.openai.com/v1"
    )
    provider = OpenAIResponsesProvider("test-key", "gpt-5.6-luna", client=client)

    async def lease_lost(*_args):
        raise LeaseLost()

    with pytest.raises(LeaseLost):
        await provider.execute(lease_payload(), lease_lost)
    assert cancelled == [True]
    await client.aclose()


async def test_openai_provider_resumes_checkpointed_response_without_duplicate_create():
    methods: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        methods.append(f"{request.method} {request.url.path}")
        if request.method == "GET" and request.url.path == "/v1/responses/resp_resume":
            return httpx.Response(200, json={
                "id": "resp_resume",
                "status": "completed",
                "output": [{
                    "type": "message",
                    "content": [{
                        "type": "output_text",
                        "text": json.dumps({"summary": "Recovered", "proposal": None}),
                    }],
                }],
                "usage": {"input_tokens": 10, "output_tokens": 5},
            })
        return httpx.Response(500)

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="https://api.openai.com/v1"
    )
    provider = OpenAIResponsesProvider("test-key", "gpt-5.6-luna", client=client)
    lease = lease_payload()
    lease["run"]["checkpoint"] = {
        "phase": "provider", "provider_response_id": "resp_resume", "status": "in_progress",
    }

    async def heartbeat(*_args):
        pass

    result = await provider.execute(lease, heartbeat)
    assert result.result["summary"] == "Recovered"
    assert methods == ["GET /v1/responses/resp_resume"]
    await client.aclose()


async def test_openai_provider_preserves_billed_usage_when_structured_output_is_malformed():
    async def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={
            "id": "resp_malformed",
            "status": "completed",
            "output": [{
                "type": "message",
                "content": [{"type": "output_text", "text": "not-json"}],
            }],
            "usage": {
                "input_tokens": 900,
                "output_tokens": 50,
                "input_tokens_details": {"cached_tokens": 100},
            },
        })

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="https://api.openai.com/v1"
    )
    provider = OpenAIResponsesProvider("test-key", "gpt-5.6-luna", client=client)

    async def heartbeat(*_args):
        pass

    with pytest.raises(ProviderExecutionError, match="invalid structured output") as caught:
        await provider.execute(lease_payload(), heartbeat)

    assert caught.value.usage_reports == [{
        "provider": "openai",
        "model_name": "gpt-5.6-luna",
        "provider_request_id": "resp_malformed",
        "input_tokens": 900,
        "output_tokens": 50,
        "cached_input_tokens": 100,
    }]
    await client.aclose()


async def test_openai_provider_preserves_billed_usage_for_incomplete_response():
    async def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={
            "id": "resp_incomplete",
            "status": "incomplete",
            "incomplete_details": {"reason": "max_output_tokens"},
            "usage": {"input_tokens": 700, "output_tokens": 300},
        })

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="https://api.openai.com/v1"
    )
    provider = OpenAIResponsesProvider("test-key", "gpt-5.6-luna", client=client)

    async def heartbeat(*_args):
        pass

    with pytest.raises(ProviderExecutionError, match="did not complete") as caught:
        await provider.execute(lease_payload(), heartbeat)

    assert caught.value.usage_reports[0]["provider_request_id"] == "resp_incomplete"
    assert caught.value.usage_reports[0]["input_tokens"] == 700
    assert caught.value.usage_reports[0]["output_tokens"] == 300
    assert caught.value.code == "provider_output_truncated"
    assert caught.value.recoverable_validation_error.startswith("provider_output_truncated:")
    await client.aclose()


async def test_anthropic_provider_returns_goal_evidence_and_full_cache_usage():
    submitted: list[dict] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        submitted.append(json.loads(request.content))
        return httpx.Response(200, json={
            "id": "msg_goal_1",
            "model": "claude-sonnet-5",
            "stop_reason": "end_turn",
            "content": [{"type": "text", "text": json.dumps({
                "summary": "The target object already exists.",
                "proposal": None,
                "goal_status": "objective_met",
                "evidence": [{
                    "claim": "Target object exists",
                    "project_state_ref": "modelObjects:target-system",
                }],
                "next_action": "Request final review.",
                "meaningful_progress": True,
            })}],
            "usage": {
                "input_tokens": 700,
                "cache_read_input_tokens": 200,
                "cache_creation_input_tokens": 100,
                "cache_creation": {
                    "ephemeral_5m_input_tokens": 60,
                    "ephemeral_1h_input_tokens": 40,
                },
                "output_tokens": 150,
            },
        })

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="https://api.anthropic.com/v1"
    )
    provider = AnthropicMessagesProvider(
        "test-key", "claude-sonnet-5", reasoning_effort="xhigh", client=client
    )
    lease = lease_payload()
    lease["run"]["checkpoint"] = {"chat_mode": "goal"}
    lease["run"]["reasoning_effort"] = "xhigh"
    heartbeats = []

    async def heartbeat(*args):
        heartbeats.append(args)

    result = await provider.execute(lease, heartbeat)
    assert result.result == {
        "summary": "The target object already exists.",
        "provider_response_id": "msg_goal_1",
        "goal_status": "objective_met",
        "evidence": [{
            "claim": "Target object exists",
            "project_state_ref": "modelObjects:target-system",
        }],
        "next_action": "Request final review.",
        "meaningful_progress": True,
    }
    assert result.proposal is None
    assert result.usage_reports == [{
        "provider": "anthropic",
        "model_name": "claude-sonnet-5",
        "provider_request_id": "msg_goal_1",
        "input_tokens": 1000,
        "output_tokens": 150,
        "cached_input_tokens": 200,
        "cache_creation_input_tokens": 100,
        "cache_creation_5m_input_tokens": 60,
        "cache_creation_1h_input_tokens": 40,
    }]
    assert submitted[0]["output_config"]["effort"] == "xhigh"
    schema = submitted[0]["output_config"]["format"]["schema"]
    assert schema["properties"]["goal_status"]["enum"] == [
        "in_progress", "needs_input", "objective_met", "failed",
    ]
    assert submitted[0]["max_tokens"] <= lease["run"]["credit_budget"] * 1000
    assert heartbeats[-1][0]["provider_response_id"] == "msg_goal_1"
    await client.aclose()


async def test_anthropic_provider_treats_max_tokens_as_recoverable_truncation_with_usage():
    async def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={
            "id": "msg_malformed",
            "model": "claude-haiku-4-5-20251001",
            "stop_reason": "max_tokens",
            "content": [{"type": "text", "text": "{"}],
            "usage": {
                "input_tokens": 400,
                "cache_read_input_tokens": 100,
                "cache_creation_input_tokens": 25,
                "output_tokens": 40,
            },
        })

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="https://api.anthropic.com/v1"
    )
    provider = AnthropicMessagesProvider(
        "test-key", "claude-haiku-4-5-20251001", client=client
    )

    async def heartbeat(*_args):
        pass

    with pytest.raises(ProviderExecutionError, match="did not complete: max_tokens") as caught:
        await provider.execute(lease_payload(), heartbeat)

    assert caught.value.code == "provider_output_truncated"
    assert caught.value.recoverable_validation_error.startswith("provider_output_truncated:")
    assert caught.value.usage_reports == [{
        "provider": "anthropic",
        "model_name": "claude-haiku-4-5-20251001",
        "provider_request_id": "msg_malformed",
        "input_tokens": 525,
        "output_tokens": 40,
        "cached_input_tokens": 100,
        "cache_creation_input_tokens": 25,
        "cache_creation_5m_input_tokens": 0,
        "cache_creation_1h_input_tokens": 0,
    }]
    await client.aclose()


async def test_anthropic_provider_counts_and_reuses_exact_prepared_message():
    requests: list[httpx.Request] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path == "/v1/messages/count_tokens":
            return httpx.Response(200, json={"input_tokens": 444})
        if request.url.path == "/v1/messages":
            return httpx.Response(200, json={
                "id": "msg_bounded",
                "model": "claude-sonnet-test",
                "stop_reason": "end_turn",
                "content": [{
                    "type": "text",
                    "text": json.dumps({"summary": "Bounded", "proposal": None}),
                }],
                "usage": {"input_tokens": 444, "output_tokens": 20},
            })
        return httpx.Response(404)

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="https://api.anthropic.com/v1"
    )
    provider = AnthropicMessagesProvider(
        "test-key", "claude-sonnet-test", client=client
    )
    lease = lease_payload()
    lease["run"]["model_name"] = "claude-sonnet-test"
    reservation = await provider.prepare_admission(lease)

    async def heartbeat(*_args):
        pass

    result = await provider.execute(lease, heartbeat)
    assert reservation["input_tokens"] == 444
    assert result.usage_reports[0]["input_tokens"] == 444
    assert [request.url.path for request in requests] == [
        "/v1/messages/count_tokens",
        "/v1/messages",
    ]
    counted = json.loads(requests[0].content)
    created = json.loads(requests[1].content)
    assert counted == {
        key: created[key] for key in ("model", "system", "messages")
    }
    assert created["max_tokens"] == reservation["max_output_tokens"]
    await client.aclose()


async def test_plan_provider_schema_forces_null_proposal_and_uses_model_default_effort():
    submitted: list[dict] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        submitted.append(json.loads(request.content))
        return httpx.Response(200, json={
            "id": "msg_plan_1", "model": "claude-haiku-4-5-20251001",
            "content": [{"type": "text", "text": json.dumps({
                "summary": "Choose the board that should anchor the plan.",
                "clarification": {
                    "question": "Which board should the plan target?",
                    "options": [
                        {"label": "Architecture", "description": "Plan against the current architecture board."},
                        {"label": "Delivery", "description": "Plan against the delivery sequencing board."},
                        {"label": "Create a new board", "description": "Keep the plan separate from existing boards."},
                    ],
                    "recommended_option": 1,
                    "recommendation_reason": "The request is primarily about delivery sequencing.",
                },
                "plan": None,
                "proposal": None,
            })}],
            "usage": {"input_tokens": 100, "output_tokens": 20},
        })

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="https://api.anthropic.com/v1"
    )
    provider = AnthropicMessagesProvider(
        "test-key", "claude-haiku-4-5-20251001", reasoning_effort=None, client=client
    )
    lease = lease_payload()
    lease["run"]["checkpoint"] = {"chat_mode": "plan"}

    async def heartbeat(*_args):
        pass

    result = await provider.execute(lease, heartbeat)
    assert result.proposal is None
    assert result.result["clarification"] == {
        "question": "Which board should the plan target?",
        "options": [
            {"label": "Architecture", "description": "Plan against the current architecture board."},
            {"label": "Delivery", "description": "Plan against the delivery sequencing board."},
            {"label": "Create a new board", "description": "Keep the plan separate from existing boards."},
        ],
        "recommended_option": 1,
        "recommendation_reason": "The request is primarily about delivery sequencing.",
    }
    schema = submitted[0]["output_config"]["format"]["schema"]
    assert schema["properties"]["proposal"] == {"type": "null"}
    plan_schema = schema["properties"]["plan"]["anyOf"][0]
    assert plan_schema["properties"]["steps"]["minItems"] == 1
    assert "maxItems" not in json.dumps(schema)
    assert "maxLength" not in json.dumps(schema)
    assert plan_schema["properties"]["acceptance_criteria"]["minItems"] == 1
    clarification_schema = schema["properties"]["clarification"]["anyOf"][0]
    assert clarification_schema["properties"]["options"]["minItems"] == 1
    assert clarification_schema["properties"]["recommended_option"]["enum"] == [0, 1, 2]
    assert "effort" not in submitted[0]["output_config"]
    await client.aclose()


async def test_plan_provider_returns_a_normalized_executable_outline():
    async def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={
            "id": "resp_plan_outline", "status": "completed",
            "output": [{"type": "message", "content": [{"type": "output_text", "text": json.dumps({
                "summary": "The BPMN delivery plan is ready for review.",
                "clarification": None,
                "plan": {
                    "title": "Pizza sales BPMN",
                    "objective": "Model the complete order-to-delivery workflow.",
                    "steps": [
                        {
                            "title": "Define participants",
                            "description": "Create customer, shop, kitchen, and delivery lanes.",
                            "acceptance_checks": ["Every task has a responsible lane."],
                        },
                        {
                            "title": "Connect the happy path",
                            "description": "Link order, payment, preparation, dispatch, and completion.",
                            "acceptance_checks": ["The process has one clear start and end."],
                        },
                    ],
                    "dependencies": ["Use the active board."],
                    "risks": ["Exception paths may require another pass."],
                    "acceptance_criteria": ["The BPMN is readable end to end."],
                },
                "proposal": None,
            })}]}],
            "usage": {"input_tokens": 100, "output_tokens": 80},
        })

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="https://api.openai.com/v1"
    )
    provider = OpenAIResponsesProvider("test-key", "gpt-5.6-luna", client=client)
    lease = lease_payload()
    lease["run"]["checkpoint"] = {"chat_mode": "plan"}

    async def heartbeat(*_args):
        pass

    result = await provider.execute(lease, heartbeat)
    assert result.result["summary"] == "The BPMN delivery plan is ready for review."
    assert result.result["plan"]["title"] == "Pizza sales BPMN"
    assert [step["title"] for step in result.result["plan"]["steps"]] == [
        "Define participants", "Connect the happy path",
    ]
    assert result.proposal is None
    await client.aclose()


async def test_provider_rejects_a_malformed_clarification_choice_set():
    async def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={
            "id": "resp_bad_clarification", "status": "completed",
            "output": [{"type": "message", "content": [{"type": "output_text", "text": json.dumps({
                "summary": "A decision is needed.",
                "clarification": {
                    "question": "Which scope?",
                    "options": [
                        {"label": "Full", "description": "Use the complete workflow."},
                        {"label": "Partial", "description": "Use a smaller workflow."},
                    ],
                    "recommended_option": 0,
                    "recommendation_reason": "It best matches the request.",
                },
                "proposal": None,
            })}]}],
            "usage": {"input_tokens": 100, "output_tokens": 30},
        })

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="https://api.openai.com/v1"
    )
    provider = OpenAIResponsesProvider("test-key", "gpt-5.6-luna", client=client)

    async def heartbeat(*_args):
        pass

    with pytest.raises(ProviderExecutionError, match="invalid clarification"):
        await provider.execute(lease_payload(), heartbeat)
    await client.aclose()


async def test_provider_refuses_fixed_prompt_that_cannot_fit_credit_budget():
    called = False

    async def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(500)

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="https://api.openai.com/v1"
    )
    provider = OpenAIResponsesProvider("test-key", "gpt-5.6-luna", client=client)
    lease = lease_payload()
    lease["run"]["credit_budget"] = 1
    lease["run"]["instructions"] = "x" * 10_000

    async def heartbeat(*_args):
        pass

    with pytest.raises(ProviderExecutionError, match="credit budget is too small"):
        await provider.execute(lease, heartbeat)
    assert called is False
    await client.aclose()


async def test_provider_reserves_enough_output_for_small_structured_specialist_runs():
    submitted: list[dict] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        submitted.append(json.loads(request.content))
        return httpx.Response(200, json={"input_tokens": 1479})

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="https://api.openai.com/v1"
    )
    provider = OpenAIResponsesProvider("test-key", "gpt-5.6-luna", client=client)
    lease = lease_payload()
    lease["run"]["credit_budget"] = 4

    reservation = await provider.prepare_admission(lease)

    assert reservation == {"input_tokens": 1479, "max_output_tokens": 2000}
    assert submitted[0]["model"] == "gpt-5.6-luna"
    await client.aclose()


@pytest.mark.parametrize(
    ("credit_budget", "target", "tier"),
    [(6, 4_000, "graph"), (8, 6_000, "graph_repair")],
)
async def test_provider_honours_server_owned_adaptive_structured_output_target(
    credit_budget: int,
    target: int,
    tier: str,
):
    submitted: list[dict] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        submitted.append(json.loads(request.content))
        return httpx.Response(200, json={"input_tokens": 1_200})

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="https://api.openai.com/v1"
    )
    provider = OpenAIResponsesProvider("test-key", "gpt-5.6-luna", client=client)
    lease = lease_payload()
    lease["run"]["credit_budget"] = credit_budget
    lease["run"]["checkpoint"] = {
        "structured_output_max_tokens": target,
        "structured_output_tier": tier,
    }

    reservation = await provider.prepare_admission(lease)

    assert reservation == {"input_tokens": 1_200, "max_output_tokens": target}
    assert submitted[0]["model"] == "gpt-5.6-luna"
    await client.aclose()


async def test_provider_reclaims_conservative_input_headroom_after_exact_count():
    async def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"input_tokens": 1_200})

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="https://api.openai.com/v1"
    )
    provider = OpenAIResponsesProvider("test-key", "gpt-5.6-luna", client=client)
    lease = lease_payload()
    lease["run"]["credit_budget"] = 6
    lease["run"]["instructions"] = "x" * 9_000
    lease["run"]["checkpoint"] = {
        "structured_output_max_tokens": 4_000,
        "structured_output_tier": "graph",
    }

    initial = provider._request_payload(lease)
    assert initial["max_output_tokens"] < 4_000
    reservation = await provider.prepare_admission(lease)

    assert reservation == {"input_tokens": 1_200, "max_output_tokens": 4_000}
    assert lease["_openai_prepared_request"]["max_output_tokens"] == 4_000
    await client.aclose()


async def test_provider_clamps_structured_output_target_to_hard_ceiling():
    provider = OpenAIResponsesProvider("test-key", "gpt-5.6-luna")
    lease = lease_payload()
    lease["run"]["credit_budget"] = 25
    lease["run"]["checkpoint"] = {"structured_output_max_tokens": 50_000}

    request = provider._request_payload(lease)

    assert request["max_output_tokens"] == 6_000
    await provider.close()


async def test_provider_keeps_target_ids_and_revision_outside_truncatable_context():
    provider = OpenAIResponsesProvider("test-key", "gpt-5.6-luna")
    lease = lease_payload()
    lease["run"]["credit_budget"] = 3
    lease["project_context"] = {
        "project": {"id": "project-exact", "name": "Acceptance"},
        "active_board": {
            "id": "board-exact",
            "name": "Target board",
            "revision": 7,
        },
        "model_objects": [{"id": str(index), "description": "x" * 2_000} for index in range(100)],
    }

    request = provider._request_payload(lease)
    user_text = request["input"][1]["content"][0]["text"]

    authority_text = user_text.split(
        "Required target authority JSON:\n", 1
    )[1].split("\n\nAdditional project context JSON:\n", 1)[0]
    assert json.loads(authority_text) == {
        "project": {"id": "project-exact", "name": "Acceptance"},
        "active_board": {
            "id": "board-exact",
            "name": "Target board",
            "revision": 7,
        },
    }
    assert "[context truncated by worker input budget]" in user_text
    await provider.close()


async def test_usage_admission_conflict_preserves_the_server_diagnostic():
    async def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(409, json={
            "detail": {
                "code": "real_ai_release_usage_exceeds_admission",
                "message": "Provider usage exceeded its counted reservation.",
            },
        })

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="http://api:8000"
    )
    api = AgentApiClient(
        "http://api:8000",
        "worker-secret-with-more-than-thirty-two-characters",
        client=client,
    )

    with pytest.raises(AgentApiError, match="exceeded its counted reservation"):
        await api.ingest_usage(
            "11111111-1111-1111-1111-111111111111",
            "lease-token-with-more-than-thirty-two-characters",
            [{
                "step_key": "specialist_bpmn",
                "provider": "openai",
                "model_name": "gpt-5.6-luna",
                "provider_request_id": "resp_test",
                "input_tokens": 1479,
                "output_tokens": 750,
            }],
        )
    await client.aclose()


async def test_provider_preflight_budget_conflict_is_not_misreported_as_a_lost_lease():
    async def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(409, json={
            "detail": {
                "code": "real_ai_release_ordinary_credit_cap",
                "message": "The release suite ordinary-run credit cap cannot admit another dispatch.",
            },
        })

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="http://api:8000"
    )
    api = AgentApiClient(
        "http://api:8000",
        "worker-secret-with-more-than-thirty-two-characters",
        client=client,
    )

    with pytest.raises(
        AgentApiError,
        match="real_ai_release_ordinary_credit_cap: The release suite ordinary-run credit cap",
    ):
        await api.preflight_provider_call(
            "11111111-1111-1111-1111-111111111111",
            "lease-token-with-more-than-thirty-two-characters",
            role="bpmn",
            step_key="specialist_bpmn",
        )
    await client.aclose()


class FakeAgentApi:
    def __init__(self, lease: dict | None) -> None:
        self.next_lease = lease
        self.heartbeats = []
        self.completions = []

    async def lease(self, _worker_id, _lease_seconds):
        value, self.next_lease = self.next_lease, None
        return value

    async def heartbeat(self, *args, **kwargs):
        self.heartbeats.append((args, kwargs))

    async def complete(self, *args, **kwargs):
        self.completions.append((args, kwargs))

    async def report_status(self, _payload):
        pass

    async def close(self):
        pass


class FakeProvider:
    name = "test-provider"
    model_name = "test-model"

    def __init__(self, *, failure: Exception | None = None) -> None:
        self.failure = failure
        self.acknowledged = []

    async def execute(self, _lease, heartbeat):
        await heartbeat({"phase": "provider"}, 50, "Working")
        if self.failure:
            raise self.failure
        return ProviderResult(
            result={"summary": "Done"}, proposal=None,
            usage_reports=[{
                "provider": self.name, "model_name": self.model_name,
                "provider_request_id": "provider-1", "input_tokens": 10,
                "output_tokens": 5, "cached_input_tokens": 0,
            }],
        )

    async def acknowledge(self, result):
        self.acknowledged.append(result)

    async def close(self):
        pass


async def test_worker_cycle_heartbeats_and_completes_governed_run():
    api = FakeAgentApi(lease_payload())
    provider = FakeProvider()
    worker = AgentWorker(
        api, provider, worker_id="worker-test", concurrency=1,
        poll_seconds=0.1, heartbeat_seconds=10, lease_seconds=120,
    )

    assert await worker.run_cycle() is True
    assert len(api.heartbeats) == 1
    assert api.completions[0][1]["outcome"] == "completed"
    assert api.completions[0][1]["result"] == {"summary": "Done"}
    assert api.completions[0][1]["usage_reports"][0]["provider_request_id"] == "provider-1"
    assert provider.acknowledged[0].result == {"summary": "Done"}
    assert await worker.run_cycle() is False


async def test_orchestrated_worker_skips_unused_run_level_provider_resolution(monkeypatch):
    import app.ai_orchestration.worker_runtime as orchestration_runtime

    lease = lease_payload()
    lease["run"]["checkpoint"] = {"chat_mode": "agent"}
    api = FakeAgentApi(lease)

    class Resolver:
        name = "multi"
        model_name = "provider-catalog"

        def __init__(self):
            self.provider_for_calls = 0

        async def provider_for(self, _lease):
            self.provider_for_calls += 1
            raise AssertionError("run-level provider resolution must not precede routed preflight")

        async def close(self):
            pass

    resolver = Resolver()
    received = {}

    async def execute_stub(**kwargs):
        received.update(kwargs)
        return ProviderResult(
            result={"summary": "Routed result"},
            proposal=None,
            usage_reports=[],
            change_set=None,
        )

    monkeypatch.setattr(orchestration_runtime, "execute_orchestrated_run", execute_stub)
    worker = AgentWorker(
        api, resolver, worker_id="worker-test", concurrency=1,
        poll_seconds=0.1, heartbeat_seconds=10, lease_seconds=120,
    )

    assert await worker.run_cycle() is True
    assert resolver.provider_for_calls == 0
    assert received["provider_resolver"] is resolver
    assert api.completions[0][1]["outcome"] == "completed"


async def test_worker_reports_sanitized_failure_without_leaking_exception_text(caplog):
    api = FakeAgentApi(lease_payload())
    worker = AgentWorker(
        api, FakeProvider(failure=RuntimeError("secret provider payload")),
        worker_id="worker-test", concurrency=1, poll_seconds=0.1,
        heartbeat_seconds=10, lease_seconds=120,
    )

    await worker.run_cycle()
    failure = api.completions[0][1]
    assert failure["outcome"] == "failed"
    assert failure["error"] == "RuntimeError: provider execution failed"
    assert "secret provider payload" not in failure["error"]
    assert "secret provider payload" not in caplog.text


async def test_worker_reports_billed_usage_even_when_provider_completion_fails():
    usage_reports = [{
        "provider": "openai",
        "model_name": "gpt-5.6-luna",
        "provider_request_id": "resp_failed_but_billed",
        "input_tokens": 950,
        "output_tokens": 50,
        "cached_input_tokens": 0,
    }]
    api = FakeAgentApi(lease_payload())
    worker = AgentWorker(
        api,
        FakeProvider(failure=ProviderExecutionError(
            "OpenAI returned invalid structured output",
            usage_reports=usage_reports,
            retryable=False,
        )),
        worker_id="worker-test",
        concurrency=1,
        poll_seconds=0.1,
        heartbeat_seconds=10,
        lease_seconds=120,
    )

    await worker.run_cycle()

    failure = api.completions[0][1]
    assert failure["outcome"] == "failed"
    assert failure["usage_reports"] == usage_reports
    assert failure["error"] == "OpenAI returned invalid structured output"
    assert failure["retryable"] is False


async def test_agent_api_transport_failure_uses_safe_retryable_error():
    async def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("private upstream detail", request=request)

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="http://api:8000"
    )
    api = AgentApiClient(
        "http://api:8000",
        "worker-secret-with-more-than-thirty-two-characters",
        client=client,
    )

    with pytest.raises(AgentApiError, match="Costruct API transport unavailable") as caught:
        await api.lease("worker-test", 120)

    assert "private upstream detail" not in str(caught.value)
    await client.aclose()


def test_agent_api_validation_failure_reports_location_without_echoing_input():
    response = httpx.Response(422, json={
        "detail": [{
            "type": "value_error",
            "loc": ["body", "proposal", "payload"],
            "msg": "Proposal payload contains unsupported fields: secret_note",
            "input": {"secret_note": "private project content"},
        }],
    })

    with pytest.raises(
        AgentApiError,
        match="proposal.payload: Proposal payload contains unsupported fields: secret_note",
    ) as caught:
        AgentApiClient._raise_for_status(response, "complete agent run")

    assert "private project content" not in str(caught.value)


def test_worker_configuration_uses_database_provider_credentials_and_validates_api_url():
    configured = Settings(
        _env_file=None,
        agent_worker_secret="worker-secret-with-more-than-thirty-two-characters",
    )
    configured.require_agent_worker_configuration()

    with pytest.raises(ValueError, match="AGENT_WORKER_API_URL"):
        Settings(
            _env_file=None,
            agent_worker_secret="worker-secret-with-more-than-thirty-two-characters",
            agent_worker_api_url="not-an-http-url",
        ).require_agent_worker_configuration()


def test_production_worker_does_not_require_unrelated_api_secrets():
    worker_settings = Settings(
        _env_file=None,
        environment="production",
        service_role="agent_worker",
        database_url="postgresql+psycopg://worker:password@database.test/costruct2",
        agent_worker_secret="worker-secret-with-more-than-thirty-two-characters",
        ai_provider_credential_secret="provider-secret-with-more-than-thirty-two-characters",
        agent_worker_api_url="http://api:8010",
    )

    assert worker_settings.database_url.startswith("postgresql+psycopg://")
    assert worker_settings.openai_api_key is None
    assert worker_settings.anthropic_api_key is None
    assert worker_settings.stripe_secret_key is None
    assert worker_settings.smtp_password is None
