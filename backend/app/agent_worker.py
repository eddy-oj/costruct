from __future__ import annotations

import argparse
import asyncio
import json
import logging
import signal
import socket
import sys
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from math import ceil
from time import monotonic
from typing import Any, Protocol

import httpx

from .config import settings
from .outbound_ai_urls import bounded_ai_request

# ``python -m app.agent_worker`` initially executes this file as ``__main__``.
# The database-backed provider resolver imports ``app.agent_worker`` lazily; make
# that import resolve to this same module so provider exceptions retain their
# class identity in the running worker.
if __name__ == "__main__":
    sys.modules.setdefault("app.agent_worker", sys.modules[__name__])

logger = logging.getLogger("costruct.agent_worker")

WORKER_VERSION = "0.1.0"
OPENAI_API_BASE = "https://api.openai.com/v1"
ANTHROPIC_API_BASE = "https://api.anthropic.com/v1"
TERMINAL_RESPONSE_STATUSES = {"completed", "failed", "cancelled", "incomplete"}
PROPOSAL_OPERATIONS = [
    "create_board",
    "create_model_object",
    "place_model_object",
    "create_canvas_node",
    "connect_nodes",
    "create_bpmn_process",
    "create_bpmn_process_v2",
    "patch_bpmn_process",
    "create_org_chart",
    "patch_org_chart",
    "create_dbml_database",
    "apply_dbml_schema_patch",
    "create_timeline",
    "patch_timeline",
    "delete_timeline",
    "create_document",
    "patch_document",
    "delete_document",
    "create_generic_canvas",
    "patch_generic_canvas",
    "organize_board_folders",
    "organize_item_folders",
]


class LeaseLost(Exception):
    pass


class AgentApiError(Exception):
    pass


class ProviderExecutionError(Exception):
    """A provider failure that may still carry billable usage from its response."""

    def __init__(
        self,
        message: str,
        *,
        usage_reports: list[dict[str, Any]] | None = None,
        retryable: bool = True,
        code: str = "provider_execution_failed",
        recoverable_validation_error: str = "",
    ) -> None:
        super().__init__(message)
        self.usage_reports = list(usage_reports or [])
        self.retryable = retryable
        self.code = code
        self.recoverable_validation_error = recoverable_validation_error


@dataclass(frozen=True)
class ProviderResult:
    result: dict[str, Any]
    proposal: dict[str, Any] | None
    usage_reports: list[dict[str, Any]]
    change_set: dict[str, Any] | None = None


def _usage_token_count(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError, OverflowError):
        return 0


def _openai_usage_reports(
    response: dict[str, Any],
    *,
    model_name: str,
    response_id: str,
) -> list[dict[str, Any]]:
    usage = response.get("usage") if isinstance(response.get("usage"), dict) else {}
    input_tokens = _usage_token_count(usage.get("input_tokens"))
    output_tokens = _usage_token_count(usage.get("output_tokens"))
    input_details = usage.get("input_tokens_details")
    cached_tokens = _usage_token_count(
        input_details.get("cached_tokens") if isinstance(input_details, dict) else 0
    )
    if input_tokens + output_tokens <= 0:
        return []
    return [{
        "provider": "openai",
        "model_name": model_name,
        "provider_request_id": response_id,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cached_input_tokens": min(cached_tokens, input_tokens),
    }]


def _anthropic_usage_reports(
    response: dict[str, Any],
    *,
    model_name: str,
    response_id: str,
) -> list[dict[str, Any]]:
    usage = response.get("usage") if isinstance(response.get("usage"), dict) else {}
    uncached_input = _usage_token_count(usage.get("input_tokens"))
    cache_read = _usage_token_count(usage.get("cache_read_input_tokens"))
    cache_creation = _usage_token_count(usage.get("cache_creation_input_tokens"))
    creation_details = (
        usage.get("cache_creation")
        if isinstance(usage.get("cache_creation"), dict)
        else {}
    )
    cache_creation_5m = _usage_token_count(
        creation_details.get("ephemeral_5m_input_tokens")
    )
    cache_creation_1h = _usage_token_count(
        creation_details.get("ephemeral_1h_input_tokens")
    )
    cache_creation = max(cache_creation, cache_creation_5m + cache_creation_1h)
    output_tokens = _usage_token_count(usage.get("output_tokens"))
    total_input = uncached_input + cache_read + cache_creation
    if total_input + output_tokens <= 0:
        return []
    return [{
        "provider": "anthropic",
        "model_name": str(response.get("model") or model_name),
        "provider_request_id": response_id,
        "input_tokens": total_input,
        "output_tokens": output_tokens,
        "cached_input_tokens": cache_read,
        "cache_creation_input_tokens": cache_creation,
        "cache_creation_5m_input_tokens": cache_creation_5m,
        "cache_creation_1h_input_tokens": cache_creation_1h,
    }]


HeartbeatCallback = Callable[[dict[str, Any], int, str], Awaitable[None]]


class AgentProvider(Protocol):
    name: str
    model_name: str

    async def execute(self, lease: dict[str, Any], heartbeat: HeartbeatCallback) -> ProviderResult: ...

    async def acknowledge(self, result: ProviderResult) -> None: ...

    async def close(self) -> None: ...


class AgentApiClient:
    def __init__(
        self,
        base_url: str,
        worker_secret: str,
        *,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._owns_client = client is None
        self.client = client or httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            headers={"X-Costruct-Worker-Secret": worker_secret},
            timeout=30,
        )

    async def lease(self, worker_id: str, lease_seconds: int) -> dict[str, Any] | None:
        response = await self._post(
            "/api/v1/agent-worker/lease",
            "lease work",
            json={"worker_id": worker_id, "lease_seconds": lease_seconds},
        )
        if response.status_code == 204:
            return None
        self._raise_for_status(response, "lease work")
        return response.json()

    async def heartbeat(
        self,
        run_id: str,
        lease_token: str,
        *,
        progress: int,
        checkpoint: dict[str, Any],
        message: str,
        lease_seconds: int,
        provider: str,
        model_name: str,
    ) -> None:
        response = await self._post(
            f"/api/v1/agent-worker/runs/{run_id}/heartbeat",
            "heartbeat agent run",
            json={
                "lease_token": lease_token,
                "progress": min(99, max(0, progress)),
                "checkpoint": checkpoint,
                "message": message[:1000],
                "lease_seconds": lease_seconds,
                "provider": provider,
                "model_name": model_name,
            },
        )
        if response.status_code in {401, 404, 409}:
            raise LeaseLost(f"Agent run {run_id} no longer has this worker lease")
        self._raise_for_status(response, "heartbeat agent run")

    async def complete(
        self,
        run_id: str,
        lease_token: str,
        *,
        outcome: str,
        result: dict[str, Any] | None = None,
        proposal: dict[str, Any] | None = None,
        change_set: dict[str, Any] | None = None,
        usage_reports: list[dict[str, Any]] | None = None,
        error: str = "",
        retryable: bool = True,
    ) -> None:
        response = await self._post(
            f"/api/v1/agent-worker/runs/{run_id}/complete",
            "complete agent run",
            json={
                "lease_token": lease_token,
                "outcome": outcome,
                "result": result or {},
                "proposal": proposal,
                "change_set": change_set,
                "usage_reports": usage_reports or [],
                "error": error[:8000],
                "retryable": retryable,
            },
        )
        if response.status_code in {401, 404} or self._lease_conflict(response):
            raise LeaseLost(f"Agent run {run_id} no longer has this worker lease")
        self._raise_for_status(response, "complete agent run")

    async def checkpoint_step(
        self,
        run_id: str,
        step_key: str,
        lease_token: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        response = await self._post(
            f"/api/v1/agent-worker/runs/{run_id}/steps/{step_key}",
            "checkpoint orchestration step",
            json={"lease_token": lease_token, **payload},
        )
        if response.status_code in {401, 404} or self._lease_conflict(response):
            raise LeaseLost(f"Agent run {run_id} no longer accepts this orchestration step")
        self._raise_for_status(response, "checkpoint orchestration step")
        value = response.json()
        return value if isinstance(value, dict) else {}

    async def preflight_provider_call(
        self,
        run_id: str,
        lease_token: str,
        *,
        role: str,
        step_key: str,
        credit_envelope: int = 2,
        stage: str = "admit",
        will_count_input: bool = True,
        preparation_token: str = "",
        expected_provider: str = "",
        expected_model_name: str = "",
        input_tokens: int | None = None,
        max_output_tokens: int | None = None,
    ) -> dict[str, Any]:
        response = await self._post(
            f"/api/v1/agent-worker/runs/{run_id}/provider-call-preflight",
            "admit orchestration provider call",
            json={
                "lease_token": lease_token,
                "role": role,
                "step_key": step_key,
                "credit_envelope": credit_envelope,
                "stage": stage,
                "will_count_input": will_count_input,
                "preparation_token": preparation_token,
                "expected_provider": expected_provider,
                "expected_model_name": expected_model_name,
                "input_tokens": input_tokens,
                "max_output_tokens": max_output_tokens,
            },
        )
        if response.status_code in {401, 404} or self._lease_conflict(response):
            raise LeaseLost(f"Agent run {run_id} cannot admit another provider call")
        self._raise_for_status(response, "admit orchestration provider call")
        value = response.json()
        return value if isinstance(value, dict) else {}

    async def ingest_usage(
        self,
        run_id: str,
        lease_token: str,
        usage_reports: list[dict[str, Any]],
    ) -> dict[str, Any]:
        if not usage_reports:
            return {"credits_recorded": 0}
        response = await self._post(
            f"/api/v1/agent-worker/runs/{run_id}/usage",
            "record orchestration provider usage",
            json={"lease_token": lease_token, "usage_reports": usage_reports},
        )
        if response.status_code in {401, 404}:
            raise LeaseLost(f"Agent run {run_id} no longer accepts provider usage")
        if response.status_code == 409:
            try:
                detail = response.json().get("detail")
            except (TypeError, ValueError):
                detail = None
            detail_code = str(detail.get("code") or "") if isinstance(detail, dict) else ""
            detail_message = (
                str(detail.get("message") or "")
                if isinstance(detail, dict)
                else str(detail or "")
            )
            lease_failure = detail_code in {
                "agent_run_lease_expired",
                "agent_run_lease_missing",
                "agent_run_lease_invalid",
            } or any(
                marker in detail_message.lower()
                for marker in ("active lease", "lease has expired", "lease token")
            )
            if lease_failure:
                raise LeaseLost(f"Agent run {run_id} no longer accepts provider usage")
        self._raise_for_status(response, "record orchestration provider usage")
        value = response.json()
        return value if isinstance(value, dict) else {}

    async def report_status(self, payload: dict[str, Any]) -> None:
        response = await self._post(
            "/api/v1/agent-worker/status",
            "report worker status",
            json=payload,
        )
        self._raise_for_status(response, "report worker status")

    async def _post(self, path: str, action: str, **kwargs: Any) -> httpx.Response:
        try:
            return await self.client.post(path, **kwargs)
        except httpx.HTTPError as exc:
            raise AgentApiError(f"Could not {action}: Costruct API transport unavailable") from exc

    async def close(self) -> None:
        if self._owns_client:
            await self.client.aclose()

    @staticmethod
    def _lease_conflict(response: httpx.Response) -> bool:
        if response.status_code != 409:
            return False
        try:
            detail = response.json().get("detail")
        except (AttributeError, TypeError, ValueError):
            detail = None
        code = str(detail.get("code") or "") if isinstance(detail, dict) else ""
        message = (
            str(detail.get("message") or "")
            if isinstance(detail, dict)
            else str(detail or "")
        ).lower()
        return code in {
            "agent_run_lease_expired",
            "agent_run_lease_missing",
            "agent_run_lease_invalid",
        } or any(marker in message for marker in (
            "active lease", "lease has expired", "lease token",
        ))

    @staticmethod
    def _raise_for_status(response: httpx.Response, action: str) -> None:
        if response.is_success:
            return
        validation_messages: list[str] = []
        try:
            detail = response.json().get("detail")
            if isinstance(detail, list):
                for item in detail[:3]:
                    if not isinstance(item, dict) or not isinstance(item.get("msg"), str):
                        continue
                    location = ".".join(str(part) for part in item.get("loc", []) if part != "body")
                    validation_messages.append(
                        f"{location}: {item['msg']}" if location else item["msg"]
                    )
            elif isinstance(detail, str):
                validation_messages.append(detail)
            elif isinstance(detail, dict):
                code = detail.get("code")
                message = detail.get("message")
                if isinstance(code, str) and isinstance(message, str):
                    validation_messages.append(f"{code}: {message}")
                elif isinstance(message, str):
                    validation_messages.append(message)
                elif isinstance(code, str):
                    validation_messages.append(code)
        except (TypeError, ValueError):
            pass
        suffix = f" ({'; '.join(validation_messages)[:500]})" if validation_messages else ""
        raise AgentApiError(
            f"Could not {action}: Costruct API returned HTTP {response.status_code}{suffix}"
        )


class OpenAIResponsesProvider:
    name = "openai"

    def __init__(
        self,
        api_key: str,
        model_name: str,
        *,
        timeout_seconds: int = 600,
        poll_seconds: float = 3,
        reasoning_effort: str | None = "low",
        credential_binding: str = "",
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.model_name = model_name
        self.poll_seconds = poll_seconds
        self.reasoning_effort = reasoning_effort
        self.credential_binding = credential_binding
        self._owns_client = client is None
        self.client = client or httpx.AsyncClient(
            base_url=OPENAI_API_BASE,
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=timeout_seconds,
            follow_redirects=False,
            trust_env=False,
        )

    async def prepare_admission(self, lease: dict[str, Any]) -> dict[str, int]:
        """Count the fully built OpenAI input before a billable response exists."""
        run = lease["run"]
        model_name = str(run.get("model_name") or self.model_name).strip()
        request = self._request_payload(lease, model_name=model_name)
        # The input-token endpoint accepts the input-affecting Responses fields.
        # Keeping the prepared create payload in this lease guarantees that the
        # exact counted input, rather than a rebuilt approximation, is dispatched.
        count_request = {
            key: request[key]
            for key in ("model", "input", "reasoning", "text")
            if key in request
        }
        try:
            response = await bounded_ai_request(
                self.client, "POST", "/responses/input_tokens", json=count_request
            )
        except httpx.TimeoutException as error:
            raise ProviderExecutionError("OpenAI input-token count timed out") from error
        except httpx.HTTPError as error:
            raise ProviderExecutionError("OpenAI input-token count transport failed") from error
        except ValueError as error:
            raise ProviderExecutionError("OpenAI returned an invalid input-token count") from error
        self._raise_provider_error(response, "count input tokens")
        try:
            input_tokens = int(response.json().get("input_tokens") or 0)
            max_output_tokens = int(request.get("max_output_tokens") or 0)
        except (AttributeError, TypeError, ValueError, OverflowError) as error:
            raise ProviderExecutionError("OpenAI returned an invalid input-token count") from error
        if input_tokens <= 0 or max_output_tokens <= 0:
            raise ProviderExecutionError("OpenAI returned a non-positive request token bound")
        max_output_tokens = _counted_structured_output_target(
            run,
            input_tokens=input_tokens,
            initial_max_output_tokens=max_output_tokens,
        )
        request["max_output_tokens"] = max_output_tokens
        lease["_openai_prepared_request"] = request
        return {
            "input_tokens": input_tokens,
            "max_output_tokens": max_output_tokens,
        }

    async def execute(self, lease: dict[str, Any], heartbeat: HeartbeatCallback) -> ProviderResult:
        run = lease["run"]
        model_name = str(run.get("model_name") or self.model_name).strip()
        checkpoint = run.get("checkpoint") if isinstance(run.get("checkpoint"), dict) else {}
        response_id = str(checkpoint.get("provider_response_id") or "")
        if response_id:
            response = await bounded_ai_request(self.client, "GET", f"/responses/{response_id}")
            self._raise_provider_error(response, "resume response")
            current = response.json()
        else:
            prepared = lease.pop("_openai_prepared_request", None)
            request = (
                prepared
                if isinstance(prepared, dict)
                else self._request_payload(lease, model_name=model_name)
            )
            if str(request.get("model") or "") != model_name:
                raise ProviderExecutionError("Prepared OpenAI request model no longer matches admission")
            response = await bounded_ai_request(self.client, "POST", "/responses", json=request)
            self._raise_provider_error(response, "create response")
            current = response.json()
            response_id = str(current.get("id") or "")
        if not response_id:
            raise ProviderExecutionError("OpenAI returned a response without an ID")

        try:
            await heartbeat(
                {"phase": "provider", "provider_response_id": response_id, "status": current.get("status")},
                20,
                "Provider response started",
            )
            while str(current.get("status")) not in TERMINAL_RESPONSE_STATUSES:
                await asyncio.sleep(self.poll_seconds)
                response = await bounded_ai_request(self.client, "GET", f"/responses/{response_id}")
                self._raise_provider_error(response, "retrieve response")
                current = response.json()
                await heartbeat(
                    {
                        "phase": "provider",
                        "provider_response_id": response_id,
                        "status": current.get("status"),
                    },
                    60,
                    "Provider response in progress",
                )
        except (LeaseLost, asyncio.CancelledError):
            await self._cancel(response_id)
            raise

        usage_reports = _openai_usage_reports(
            current,
            model_name=model_name,
            response_id=response_id,
        )
        if current.get("status") != "completed":
            error = current.get("error") if isinstance(current.get("error"), dict) else {}
            incomplete = (
                current.get("incomplete_details")
                if isinstance(current.get("incomplete_details"), dict)
                else {}
            )
            code = str(error.get("code") or incomplete.get("reason") or current.get("status"))
            truncated = current.get("status") == "incomplete" and code == "max_output_tokens"
            raise ProviderExecutionError(
                f"OpenAI response did not complete: {code[:300]}",
                usage_reports=usage_reports,
                code="provider_output_truncated" if truncated else "provider_response_incomplete",
                recoverable_validation_error=(
                    "provider_output_truncated: the provider reached the structured-output limit; "
                    "return one complete replacement without commentary"
                    if truncated else ""
                ),
            )
        if not usage_reports:
            raise ProviderExecutionError(
                "OpenAI completed the response without billable usage metadata",
                retryable=False,
                code="provider_usage_missing",
            )

        try:
            parsed = self._parse_output(current)
            proposal = _proposal_from_parsed(
                parsed,
                provider=self.name,
                run_id=str(run["id"]),
                attempt=int(run.get("attempt") or 0),
            )
            normalized_result = _normalized_result(
                parsed,
                response_id=response_id,
                chat_mode=_chat_mode(run),
            )
            if normalized_result.get("goal_status") == "objective_met" and proposal is not None:
                raise ProviderExecutionError(
                    "A completed Goal response cannot also contain a proposal"
                )
        except ProviderExecutionError as error:
            raise ProviderExecutionError(
                str(error),
                usage_reports=error.usage_reports or usage_reports,
                retryable=error.retryable,
                code=error.code,
                recoverable_validation_error=error.recoverable_validation_error,
            ) from error
        return ProviderResult(
            result=normalized_result,
            proposal=proposal,
            usage_reports=usage_reports,
        )

    def _request_payload(self, lease: dict[str, Any], *, model_name: str | None = None) -> dict[str, Any]:
        run = lease["run"]
        mode = _chat_mode(run)
        checkpoint = run.get("checkpoint") if isinstance(run.get("checkpoint"), dict) else {}
        specialist_domain = str(checkpoint.get("specialist_domain") or "").strip()
        developer_instructions = _developer_instructions(
            mode, specialist_domain=specialist_domain
        )
        authority = _provider_target_authority(lease.get("project_context"))
        prefix = (
            f"Task title: {run['title']}\n\nInstructions:\n{run['instructions']}\n\n"
            f"Required target authority JSON:\n{authority}\n\nAdditional project context JSON:\n"
        )
        budget = _provider_request_budget(
            run,
            fixed_text=developer_instructions + prefix,
            vision_attachments=lease.get("vision_attachments", []),
        )
        context = _bounded_json(
            lease.get("project_context", {}), max_chars=budget.context_char_budget
        )
        user_content: list[dict[str, Any]] = [{
            "type": "input_text",
            "text": (
                prefix + context
            ),
        }]
        for attachment in lease.get("vision_attachments", [])[:3]:
            if not isinstance(attachment, dict) or not attachment.get("base64") or not attachment.get("media_type"):
                continue
            user_content.extend([
                {"type": "input_text", "text": f"Vision source [{attachment.get('source_id')}] — {attachment.get('filename', 'image')}"},
                {"type": "input_image", "image_url": f"data:{attachment['media_type']};base64,{attachment['base64']}", "detail": "auto"},
            ])
        payload: dict[str, Any] = {
            "model": model_name or self.model_name,
            "background": True,
            "store": True,
            "input": [
                {
                    "role": "developer",
                    "content": developer_instructions,
                },
                {
                    "role": "user",
                    "content": user_content,
                },
            ],
            "text": {"verbosity": "low", "format": _structured_output_format(mode)},
            "max_output_tokens": budget.max_output_tokens,
            "metadata": {
                "costruct_agent_run_id": str(run["id"]),
                "costruct_attempt": str(run["attempt"]),
            },
        }
        effort = str(run.get("reasoning_effort") or self.reasoning_effort or "").strip()
        if effort:
            payload["reasoning"] = {"effort": effort}
        return payload

    @staticmethod
    def _parse_output(response: dict[str, Any]) -> dict[str, Any]:
        for item in response.get("output", []):
            if not isinstance(item, dict) or item.get("type") != "message":
                continue
            for content in item.get("content", []):
                if isinstance(content, dict) and content.get("type") == "output_text":
                    try:
                        parsed = json.loads(str(content.get("text") or ""))
                    except json.JSONDecodeError as exc:
                        raise ProviderExecutionError("OpenAI returned invalid structured output") from exc
                    if isinstance(parsed, dict):
                        return parsed
        raise ProviderExecutionError("OpenAI response contained no structured output")

    async def _cancel(self, response_id: str) -> None:
        try:
            await bounded_ai_request(self.client, "POST", f"/responses/{response_id}/cancel")
        except Exception:
            logger.warning("Could not cancel provider response: response_id=%s", response_id)

    async def acknowledge(self, result: ProviderResult) -> None:
        response_id = str(result.result.get("provider_response_id") or "")
        if not response_id:
            return
        try:
            response = await bounded_ai_request(self.client, "DELETE", f"/responses/{response_id}")
            if not response.is_success and response.status_code != 404:
                logger.warning(
                    "Could not delete completed provider response: response_id=%s status=%s",
                    response_id,
                    response.status_code,
                )
        except Exception:
            logger.warning("Could not delete completed provider response: response_id=%s", response_id)

    @staticmethod
    def _raise_provider_error(response: httpx.Response, action: str) -> None:
        if response.is_success:
            return
        code = "unknown"
        try:
            error = response.json().get("error", {})
            code = str(error.get("code") or error.get("type") or "unknown")
        except (TypeError, ValueError):
            pass
        raise ProviderExecutionError(
            f"Could not {action}: OpenAI returned HTTP {response.status_code} ({code[:120]})"
        )

    async def close(self) -> None:
        if self._owns_client:
            await self.client.aclose()


class AnthropicMessagesProvider:
    name = "anthropic"

    def __init__(
        self,
        api_key: str,
        model_name: str,
        *,
        timeout_seconds: int = 600,
        reasoning_effort: str | None = None,
        credential_binding: str = "",
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.model_name = model_name
        self.reasoning_effort = reasoning_effort
        self.credential_binding = credential_binding
        self._owns_client = client is None
        self.client = client or httpx.AsyncClient(
            base_url=ANTHROPIC_API_BASE,
            headers={
                "x-api-key": api_key,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            },
            timeout=timeout_seconds,
            follow_redirects=False,
            trust_env=False,
        )

    async def prepare_admission(self, lease: dict[str, Any]) -> dict[str, int]:
        """Count the exact Anthropic message before admitting a billed call."""
        run = lease["run"]
        model_name = str(run.get("model_name") or self.model_name).strip()
        request = self._request_payload(lease, model_name=model_name)
        count_request = {
            key: request[key]
            for key in ("model", "system", "messages")
            if key in request
        }
        try:
            response = await bounded_ai_request(
                self.client, "POST", "/messages/count_tokens", json=count_request
            )
        except httpx.TimeoutException as error:
            raise ProviderExecutionError("Anthropic input-token count timed out") from error
        except httpx.HTTPError as error:
            raise ProviderExecutionError("Anthropic input-token count transport failed") from error
        except ValueError as error:
            raise ProviderExecutionError("Anthropic returned an invalid input-token count") from error
        self._raise_provider_error(response, "count input tokens")
        try:
            input_tokens = int(response.json().get("input_tokens") or 0)
            max_output_tokens = int(request.get("max_tokens") or 0)
        except (AttributeError, TypeError, ValueError, OverflowError) as error:
            raise ProviderExecutionError("Anthropic returned an invalid input-token count") from error
        if input_tokens <= 0 or max_output_tokens <= 0:
            raise ProviderExecutionError("Anthropic returned a non-positive request token bound")
        max_output_tokens = _counted_structured_output_target(
            run,
            input_tokens=input_tokens,
            initial_max_output_tokens=max_output_tokens,
        )
        request["max_tokens"] = max_output_tokens
        lease["_anthropic_prepared_request"] = request
        return {
            "input_tokens": input_tokens,
            "max_output_tokens": max_output_tokens,
        }

    async def execute(self, lease: dict[str, Any], heartbeat: HeartbeatCallback) -> ProviderResult:
        run = lease["run"]
        model_name = str(run.get("model_name") or self.model_name).strip()
        prepared = lease.pop("_anthropic_prepared_request", None)
        request = (
            prepared
            if isinstance(prepared, dict)
            else self._request_payload(lease, model_name=model_name)
        )
        if str(request.get("model") or "") != model_name:
            raise ProviderExecutionError("Prepared Anthropic request model no longer matches admission")
        await heartbeat({"phase": "provider", "status": "requesting"}, 20, "Provider request started")
        try:
            response = await bounded_ai_request(self.client, "POST", "/messages", json=request)
        except httpx.TimeoutException as error:
            raise ProviderExecutionError("Anthropic request timed out") from error
        except httpx.HTTPError as error:
            raise ProviderExecutionError("Anthropic transport request failed") from error
        except ValueError as error:
            raise ProviderExecutionError("Anthropic returned an invalid or oversized response") from error
        self._raise_provider_error(response, "create message")
        data = response.json()
        response_id = str(data.get("id") or "")
        if not response_id:
            raise ProviderExecutionError("Anthropic returned a message without an ID")
        await heartbeat(
            {"phase": "provider", "provider_response_id": response_id, "status": "completed"},
            80,
            "Provider response completed",
        )
        usage_reports = _anthropic_usage_reports(
            data,
            model_name=model_name,
            response_id=response_id,
        )
        if str(data.get("stop_reason") or "") == "max_tokens":
            raise ProviderExecutionError(
                "Anthropic response did not complete: max_tokens",
                usage_reports=usage_reports,
                code="provider_output_truncated",
                recoverable_validation_error=(
                    "provider_output_truncated: the provider reached the structured-output limit; "
                    "return one complete replacement without commentary"
                ),
            )
        if not usage_reports:
            raise ProviderExecutionError(
                "Anthropic completed the message without billable usage metadata",
                retryable=False,
                code="provider_usage_missing",
            )
        try:
            parsed = self._parse_output(data)
            proposal = _proposal_from_parsed(
                parsed,
                provider=self.name,
                run_id=str(run["id"]),
                attempt=int(run.get("attempt") or 0),
            )
            mode = _chat_mode(run)
            normalized_result = _normalized_result(parsed, response_id=response_id, chat_mode=mode)
            if normalized_result.get("goal_status") == "objective_met" and proposal is not None:
                raise ProviderExecutionError(
                    "A completed Goal response cannot also contain a proposal"
                )
        except ProviderExecutionError as error:
            raise ProviderExecutionError(
                str(error),
                usage_reports=error.usage_reports or usage_reports,
                retryable=error.retryable,
                code=error.code,
                recoverable_validation_error=error.recoverable_validation_error,
            ) from error
        return ProviderResult(
            result=normalized_result,
            proposal=proposal,
            usage_reports=usage_reports,
        )

    def _request_payload(self, lease: dict[str, Any], *, model_name: str) -> dict[str, Any]:
        run = lease["run"]
        mode = _chat_mode(run)
        checkpoint = run.get("checkpoint") if isinstance(run.get("checkpoint"), dict) else {}
        specialist_domain = str(checkpoint.get("specialist_domain") or "").strip()
        developer_instructions = _developer_instructions(
            mode, specialist_domain=specialist_domain
        )
        prefix = f"Task title: {run['title']}\n\nInstructions:\n{run['instructions']}\n\nProject context JSON:\n"
        budget = _provider_request_budget(
            run,
            fixed_text=developer_instructions + prefix,
            vision_attachments=lease.get("vision_attachments", []),
        )
        context = _bounded_json(
            lease.get("project_context", {}), max_chars=budget.context_char_budget
        )
        content: list[dict[str, Any]] = [{"type": "text", "text": prefix + context}]
        for attachment in lease.get("vision_attachments", [])[:3]:
            if not isinstance(attachment, dict) or not attachment.get("base64") or not attachment.get("media_type"):
                continue
            content.extend([
                {
                    "type": "text",
                    "text": f"Vision source [{attachment.get('source_id')}] — {attachment.get('filename', 'image')}",
                },
                {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": attachment["media_type"],
                        "data": attachment["base64"],
                    },
                },
            ])
        output_config: dict[str, Any] = {
            "format": {"type": "json_schema", "schema": _anthropic_result_json_schema(mode)}
        }
        effort = str(run.get("reasoning_effort") or self.reasoning_effort or "").strip()
        if effort:
            output_config["effort"] = effort
        return {
            "model": model_name,
            "max_tokens": budget.max_output_tokens,
            "system": developer_instructions,
            "messages": [{"role": "user", "content": content}],
            "output_config": output_config,
        }

    @staticmethod
    def _parse_output(response: dict[str, Any]) -> dict[str, Any]:
        for block in response.get("content", []):
            if not isinstance(block, dict) or block.get("type") != "text":
                continue
            try:
                parsed = json.loads(str(block.get("text") or ""))
            except json.JSONDecodeError as error:
                raise ProviderExecutionError("Anthropic returned invalid structured output") from error
            if isinstance(parsed, dict):
                return parsed
        raise ProviderExecutionError("Anthropic response contained no structured output")

    @staticmethod
    def _raise_provider_error(response: httpx.Response, action: str) -> None:
        if response.is_success:
            return
        code = "unknown"
        message = ""
        try:
            error = response.json().get("error", {})
            code = str(error.get("type") or "unknown")
            message = str(error.get("message") or "").strip()
        except (TypeError, ValueError):
            pass
        detail = f": {message[:500]}" if message else ""
        raise ProviderExecutionError(
            f"Could not {action}: Anthropic returned HTTP {response.status_code} ({code[:120]}){detail}"
        )

    async def acknowledge(self, _result: ProviderResult) -> None:
        return None

    async def close(self) -> None:
        if self._owns_client:
            await self.client.aclose()


class AgentWorker:
    def __init__(
        self,
        api: AgentApiClient,
        provider: AgentProvider,
        *,
        worker_id: str,
        concurrency: int,
        poll_seconds: float,
        heartbeat_seconds: int,
        lease_seconds: int,
    ) -> None:
        self.api = api
        self.provider = provider
        self.worker_id = worker_id
        self.concurrency = concurrency
        self.poll_seconds = poll_seconds
        self.heartbeat_seconds = heartbeat_seconds
        self.lease_seconds = lease_seconds
        self.started_at = datetime.now(timezone.utc)
        self.stop_event = asyncio.Event()
        self.active: set[asyncio.Task[None]] = set()
        self.last_error = ""
        self._last_status_report = 0.0
        self._last_status_signature: tuple[str, int, str] | None = None

    async def run(self) -> None:
        backoff = self.poll_seconds
        try:
            while not self.stop_event.is_set():
                self._collect_finished()
                leased_any = False
                try:
                    while len(self.active) < self.concurrency and not self.stop_event.is_set():
                        lease = await self.api.lease(self.worker_id, self.lease_seconds)
                        if lease is None:
                            break
                        task = asyncio.create_task(self._process(lease))
                        self.active.add(task)
                        leased_any = True
                    self.last_error = ""
                    backoff = self.poll_seconds
                    await self._report("online")
                except AgentApiError as exc:
                    self.last_error = str(exc)
                    logger.error("Agent API unavailable: %s", exc)
                    backoff = min(30, max(self.poll_seconds, backoff * 2))

                if leased_any:
                    await asyncio.sleep(0)
                    continue
                await self._wait(backoff)
        finally:
            for task in self.active:
                task.cancel()
            if self.active:
                await asyncio.gather(*self.active, return_exceptions=True)
            await self._report("stopping", suppress_errors=True, force=True)
            await self.provider.close()
            await self.api.close()

    async def run_cycle(self) -> bool:
        """Lease at most one job and process it; used by deterministic tests and one-shot operation."""
        lease = await self.api.lease(self.worker_id, self.lease_seconds)
        if lease is None:
            return False
        await self._process(lease)
        return True

    async def _process(self, lease: dict[str, Any]) -> None:
        run = lease["run"]
        run_id = str(run["id"])
        lease_token = str(lease["lease_token"])
        run_checkpoint = run.get("checkpoint") if isinstance(run.get("checkpoint"), dict) else {}
        orchestrated = str(run_checkpoint.get("chat_mode") or "") in {
            "advisor", "plan", "agent", "goal",
        }
        execution_provider: AgentProvider = self.provider
        dynamic_provider = False
        provider_factory = getattr(self.provider, "provider_for", None)
        try:
            # Routed runs resolve the current provider/model/Depth independently
            # for each role after server-side preflight. Resolving the stale
            # run-level model first would incorrectly defeat valid role
            # overrides and create an unused provider client.
            if not orchestrated and provider_factory is not None:
                execution_provider = await provider_factory(lease)
                dynamic_provider = True
        except Exception as exc:
            logger.error(
                "Agent provider resolution failed: run_id=%s error_type=%s",
                run_id,
                type(exc).__name__,
            )
            try:
                await self.api.complete(
                    run_id,
                    lease_token,
                    outcome="failed",
                    error=_safe_error(exc),
                )
            except (LeaseLost, AgentApiError):
                pass
            return
        execution_model = str(run.get("model_name") or execution_provider.model_name)
        last_heartbeat = 0.0

        async def heartbeat(checkpoint: dict[str, Any], progress: int, message: str) -> None:
            nonlocal last_heartbeat
            now = monotonic()
            if last_heartbeat and now - last_heartbeat < self.heartbeat_seconds:
                return
            await self.api.heartbeat(
                run_id,
                lease_token,
                progress=progress,
                checkpoint=checkpoint,
                message=message,
                lease_seconds=self.lease_seconds,
                provider=execution_provider.name,
                model_name=execution_model,
            )
            last_heartbeat = now

        try:
            if orchestrated:
                from .ai_orchestration.worker_runtime import execute_orchestrated_run

                result = await execute_orchestrated_run(
                    lease=lease,
                    api=self.api,
                    provider_resolver=self.provider,
                    fallback_provider=execution_provider,
                    lease_seconds=self.lease_seconds,
                )
            else:
                result = await execution_provider.execute(lease, heartbeat)
            await self.api.complete(
                run_id,
                lease_token,
                outcome="completed",
                result=result.result,
                proposal=result.proposal,
                change_set=result.change_set,
                usage_reports=result.usage_reports,
            )
            if not orchestrated:
                await execution_provider.acknowledge(result)
        except LeaseLost:
            logger.info("Agent lease ended before completion: run_id=%s", run_id)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            error = _safe_error(exc)
            logger.error(
                "Agent provider attempt failed: run_id=%s error_type=%s error=%s",
                run_id,
                type(exc).__name__,
                error,
            )
            try:
                await self.api.complete(
                    run_id,
                    lease_token,
                    outcome="failed",
                    usage_reports=(
                        exc.usage_reports
                        if isinstance(exc, ProviderExecutionError)
                        else []
                    ),
                    error=error,
                    retryable=(
                        exc.retryable
                        if isinstance(exc, ProviderExecutionError)
                        else True
                    ),
                )
            except (LeaseLost, AgentApiError) as report_error:
                logger.info(
                    "Could not report agent failure: run_id=%s error_type=%s",
                    run_id,
                    type(report_error).__name__,
                )
        finally:
            if dynamic_provider:
                await execution_provider.close()

    def _collect_finished(self) -> None:
        finished = {task for task in self.active if task.done()}
        self.active -= finished
        for task in finished:
            try:
                task.result()
            except asyncio.CancelledError:
                pass
            except Exception as exc:
                logger.error("Unexpected agent worker task failure: error_type=%s", type(exc).__name__)

    async def _report(
        self,
        status: str,
        *,
        suppress_errors: bool = False,
        force: bool = False,
    ) -> None:
        signature = (status, min(len(self.active), self.concurrency), self.last_error[:500])
        now = monotonic()
        if (
            not force
            and signature == self._last_status_signature
            and now - self._last_status_report < self.heartbeat_seconds
        ):
            return
        try:
            await self.api.report_status({
                "worker_id": self.worker_id,
                "kind": "agent",
                "status": status,
                "capacity": self.concurrency,
                "active_jobs": min(len(self.active), self.concurrency),
                "provider": self.provider.name,
                "model_name": self.provider.model_name,
                "version": WORKER_VERSION,
                "started_at": self.started_at.isoformat(),
                "details": {"last_error": self.last_error[:500]},
            })
            self._last_status_signature = signature
            self._last_status_report = now
        except AgentApiError:
            if not suppress_errors:
                raise

    async def _wait(self, seconds: float) -> None:
        try:
            await asyncio.wait_for(self.stop_event.wait(), timeout=seconds)
        except TimeoutError:
            pass


def _result_json_schema(chat_mode: str) -> dict[str, Any]:
    proposal = {
        "type": "object",
        "properties": {
            "operation": {"type": "string", "enum": PROPOSAL_OPERATIONS},
            "summary": {"type": "string", "maxLength": 300},
            "payload_json": {"type": "string"},
        },
        "required": ["operation", "summary", "payload_json"],
        "additionalProperties": False,
    }
    clarification = {
        "type": "object",
        "properties": {
            "question": {"type": "string", "maxLength": 1000},
            "options": {
                "type": "array",
                "minItems": 3,
                "maxItems": 3,
                "items": {
                    "type": "object",
                    "properties": {
                        "label": {"type": "string", "maxLength": 160},
                        "description": {"type": "string", "maxLength": 600},
                    },
                    "required": ["label", "description"],
                    "additionalProperties": False,
                },
            },
            "recommended_option": {"type": "integer", "enum": [0, 1, 2]},
            "recommendation_reason": {"type": "string", "maxLength": 1000},
        },
        "required": [
            "question", "options", "recommended_option", "recommendation_reason",
        ],
        "additionalProperties": False,
    }
    structured_plan = {
        "type": "object",
        "properties": {
            "title": {"type": "string", "maxLength": 240},
            "objective": {"type": "string", "maxLength": 1200},
            "steps": {
                "type": "array",
                "minItems": 2,
                "maxItems": 12,
                "items": {
                    "type": "object",
                    "properties": {
                        "title": {"type": "string", "maxLength": 200},
                        "description": {"type": "string", "maxLength": 1200},
                        "acceptance_checks": {
                            "type": "array",
                            "maxItems": 6,
                            "items": {"type": "string", "maxLength": 500},
                        },
                    },
                    "required": ["title", "description", "acceptance_checks"],
                    "additionalProperties": False,
                },
            },
            "dependencies": {
                "type": "array",
                "maxItems": 10,
                "items": {"type": "string", "maxLength": 500},
            },
            "risks": {
                "type": "array",
                "maxItems": 10,
                "items": {"type": "string", "maxLength": 500},
            },
            "acceptance_criteria": {
                "type": "array",
                "minItems": 1,
                "maxItems": 12,
                "items": {"type": "string", "maxLength": 500},
            },
        },
        "required": ["title", "objective", "steps", "dependencies", "risks", "acceptance_criteria"],
        "additionalProperties": False,
    }
    properties: dict[str, Any] = {
        "summary": {"type": "string", "maxLength": 1200},
        "clarification": {"anyOf": [clarification, {"type": "null"}]},
        "plan": (
            {"anyOf": [structured_plan, {"type": "null"}]}
            if chat_mode == "plan"
            else {"type": "null"}
        ),
        "proposal": (
            {"anyOf": [proposal, {"type": "null"}]}
            if chat_mode in {"agent", "goal"}
            else {"type": "null"}
        ),
    }
    required = ["summary", "clarification", "plan", "proposal"]
    if chat_mode == "goal":
        properties.update({
            "goal_status": {
                "type": "string",
                "enum": ["in_progress", "needs_input", "objective_met", "failed"],
            },
            "evidence": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "claim": {"type": "string"},
                        "project_state_ref": {"type": "string"},
                    },
                    "required": ["claim", "project_state_ref"],
                    "additionalProperties": False,
                },
            },
            "next_action": {"type": "string"},
            "meaningful_progress": {"type": "boolean"},
        })
        required.extend(["goal_status", "evidence", "next_action", "meaningful_progress"])
    return {
        "type": "object",
        "properties": properties,
        "required": required,
        "additionalProperties": False,
    }


def _anthropic_result_json_schema(chat_mode: str) -> dict[str, Any]:
    """Return the same contract using the subset Anthropic accepts.

    Anthropic structured outputs currently reject ``maxItems`` and
    ``maxLength`` and only accept array ``minItems`` values of zero or one.
    Exact limits remain enforced by the normalizers after the response is
    decoded, so provider compatibility does not weaken the server boundary.
    """
    schema = _result_json_schema(chat_mode)

    def normalize(node: Any) -> None:
        if isinstance(node, dict):
            minimum = node.get("minItems")
            if isinstance(minimum, int) and minimum > 1:
                node["minItems"] = 1
            node.pop("maxItems", None)
            node.pop("maxLength", None)
            for child in node.values():
                normalize(child)
        elif isinstance(node, list):
            for child in node:
                normalize(child)

    normalize(schema)
    return schema


def _structured_output_format(chat_mode: str) -> dict[str, Any]:
    return {
        "type": "json_schema",
        "name": "costruct_agent_result",
        "strict": True,
        "schema": _result_json_schema(chat_mode),
    }


def _chat_mode(run: dict[str, Any]) -> str:
    checkpoint = run.get("checkpoint") if isinstance(run.get("checkpoint"), dict) else {}
    mode = str(checkpoint.get("chat_mode") or "agent").strip()
    return "plan" if mode in {"guided", "planning"} else mode if mode in {"advisor", "plan", "agent", "goal"} else "agent"


def _normalized_result(
    parsed: dict[str, Any],
    *,
    response_id: str,
    chat_mode: str,
) -> dict[str, Any]:
    clarification = _normalized_clarification(parsed.get("clarification"))
    plan = _normalized_plan(parsed.get("plan")) if chat_mode == "plan" else None
    result: dict[str, Any] = {
        "summary": str(parsed.get("summary") or "")[:1200],
        "provider_response_id": response_id,
    }
    if clarification is not None:
        result["clarification"] = clarification
    if chat_mode == "plan":
        if clarification is not None and plan is not None:
            raise ProviderExecutionError("A Plan response cannot return a plan and clarification together")
        if clarification is None and plan is None:
            raise ProviderExecutionError("A completed Plan response must return a structured plan")
        if plan is not None:
            result["plan"] = plan
    if chat_mode != "goal":
        return result
    evidence = parsed.get("evidence") if isinstance(parsed.get("evidence"), list) else []
    result.update({
        "goal_status": str(parsed.get("goal_status") or "failed"),
        "evidence": [
            {
                "claim": str(item.get("claim") or "")[:1000],
                "project_state_ref": str(item.get("project_state_ref") or "")[:500],
            }
            for item in evidence[:100]
            if isinstance(item, dict)
        ],
        "next_action": str(parsed.get("next_action") or "")[:2000],
        "meaningful_progress": bool(parsed.get("meaningful_progress")),
    })
    if result["goal_status"] == "needs_input" and clarification is None:
        raise ProviderExecutionError(
            "A Goal response that needs input must return a structured clarification"
        )
    return result


def _normalized_clarification(value: Any) -> dict[str, Any] | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ProviderExecutionError("The provider returned an invalid clarification")
    question = str(value.get("question") or "").strip()
    reason = str(value.get("recommendation_reason") or "").strip()
    options = value.get("options")
    recommended = value.get("recommended_option")
    if (
        not question
        or not reason
        or not isinstance(options, list)
        or len(options) != 3
        or isinstance(recommended, bool)
        or not isinstance(recommended, int)
        or recommended not in {0, 1, 2}
    ):
        raise ProviderExecutionError("The provider returned an invalid clarification")
    normalized_options: list[dict[str, str]] = []
    labels: set[str] = set()
    for option in options:
        if not isinstance(option, dict):
            raise ProviderExecutionError("The provider returned an invalid clarification option")
        label = str(option.get("label") or "").strip()
        description = str(option.get("description") or "").strip()
        if not label or not description or label.casefold() in labels:
            raise ProviderExecutionError("The provider returned an invalid clarification option")
        labels.add(label.casefold())
        normalized_options.append({
            "label": label[:160],
            "description": description[:600],
        })
    return {
        "question": question[:1000],
        "options": normalized_options,
        "recommended_option": recommended,
        "recommendation_reason": reason[:1000],
    }


def _normalized_plan(value: Any) -> dict[str, Any] | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ProviderExecutionError("The provider returned an invalid structured plan")
    title = str(value.get("title") or "").strip()
    objective = str(value.get("objective") or "").strip()
    raw_steps = value.get("steps")
    if not title or not objective or not isinstance(raw_steps, list) or not 2 <= len(raw_steps) <= 12:
        raise ProviderExecutionError("The provider returned an invalid structured plan")

    steps: list[dict[str, Any]] = []
    for raw_step in raw_steps:
        if not isinstance(raw_step, dict):
            raise ProviderExecutionError("The provider returned an invalid plan step")
        step_title = str(raw_step.get("title") or "").strip()
        description = str(raw_step.get("description") or "").strip()
        raw_checks = raw_step.get("acceptance_checks")
        if not step_title or not description or not isinstance(raw_checks, list) or len(raw_checks) > 6:
            raise ProviderExecutionError("The provider returned an invalid plan step")
        checks = [str(check).strip()[:500] for check in raw_checks if str(check).strip()]
        if len(checks) != len(raw_checks):
            raise ProviderExecutionError("The provider returned an invalid plan acceptance check")
        steps.append({
            "title": step_title[:200],
            "description": description[:1200],
            "acceptance_checks": checks,
        })

    def bounded_list(name: str, maximum: int, *, required: bool = False) -> list[str]:
        raw_items = value.get(name)
        if not isinstance(raw_items, list) or len(raw_items) > maximum:
            raise ProviderExecutionError("The provider returned an invalid structured plan")
        items = [str(item).strip()[:500] for item in raw_items if str(item).strip()]
        if len(items) != len(raw_items) or (required and not items):
            raise ProviderExecutionError("The provider returned an invalid structured plan")
        return items

    return {
        "title": title[:240],
        "objective": objective[:1200],
        "steps": steps,
        "dependencies": bounded_list("dependencies", 10),
        "risks": bounded_list("risks", 10),
        "acceptance_criteria": bounded_list("acceptance_criteria", 12, required=True),
    }


def _proposal_from_parsed(
    parsed: dict[str, Any],
    *,
    provider: str,
    run_id: str,
    attempt: int,
) -> dict[str, Any] | None:
    raw_proposal = parsed.get("proposal")
    if raw_proposal is None:
        return None
    if not isinstance(raw_proposal, dict):
        raise ProviderExecutionError(f"{provider.title()} returned an invalid proposal")
    try:
        payload = json.loads(str(raw_proposal["payload_json"]))
        operation = str(raw_proposal["operation"])
        summary = str(raw_proposal["summary"])
    except (KeyError, TypeError, json.JSONDecodeError) as error:
        raise ProviderExecutionError(f"{provider.title()} returned an invalid proposal payload") from error
    if operation not in PROPOSAL_OPERATIONS or not isinstance(payload, dict):
        raise ProviderExecutionError(f"{provider.title()} returned an unsupported proposal")
    return {
        "operation": operation,
        "summary": summary[:300],
        "payload": payload,
        "idempotency_key": f"{provider}-{run_id}-{attempt}",
    }


def _developer_instructions(chat_mode: str, *, specialist_domain: str = "") -> str:
    shared = (
        "Analyse only the supplied Costruct project context and user instructions. Use existing board, node, "
        "model-object, version, and Goal identifiers exactly; never invent an identifier for an existing entity. "
        "Never claim a project change occurred merely because you proposed it. When a material user decision is "
        "needed, return one clarification containing exactly three distinct options, mark the strongest option with "
        "recommended_option, and explain the recommendation briefly. Make every option a complete response the user "
        "can select directly. The interface supplies a separate free-text alternative. Return clarification as null "
        "when no user decision is needed. "
    )
    if specialist_domain:
        if chat_mode == "goal":
            return shared + (
                f"Act only as the bounded {specialist_domain.replace('_', ' ')} Goal specialist and follow the "
                "specialist contract in the task instructions exactly. Return plan as null. If a validated mutation "
                "is still required, return exactly one allowlisted proposal with goal_status=in_progress and "
                "meaningful_progress=true. If the current supplied project state proves this domain's objective is "
                "already met, return proposal as null, goal_status=objective_met, and non-empty evidence whose "
                "project_state_ref values identify current canonical project entities or versions. Never combine a "
                "proposal with objective_met. If a user decision is required, return proposal as null, "
                "goal_status=needs_input, and the normal three-option clarification with one recommendation. Do not "
                "claim completion from an intended change, an old version, or unreferenced prose."
            )
        return shared + (
            f"Act only as the bounded {specialist_domain.replace('_', ' ')} orchestration role. "
            "Follow the specialist contract in the task instructions exactly. Return plan and clarification as null. "
            "For an intent-router role, return proposal as null and put only the requested machine-readable routing "
            "value in summary. For a content specialist, return at most one operation from that specialist's explicit "
            "allowlist in proposal, with its arguments encoded only in payload_json; never substitute a generic "
            "canvas operation for a semantic domain. Do not claim that a mutation was applied."
        )
    if chat_mode == "advisor":
        return shared + "Act as a read-only advisor. Return useful advice and always return plan and proposal as null."
    if chat_mode == "plan":
        return shared + (
            "Act as a guided planning assistant. If material requirements are ambiguous, use the structured "
            "clarification contract for one focused question and return plan as null. Otherwise return clarification "
            "as null and produce a concrete structured plan with a short title and objective, two to twelve ordered "
            "implementation steps, step-level acceptance checks, dependencies, risks, and final acceptance criteria. "
            "Keep summary to one or two sentences because the interface renders the structured plan separately. "
            "Always return proposal as null."
        )
    proposal_contract = (
        "Return at most one proposal using an allowed operation, or null when no safe supported mutation is "
        "available. Put operation arguments only in payload_json. Payload contracts: create_board requires name; "
        "create_model_object requires name and may include object_type and metadata; place_model_object requires "
        "board_id, model_object_id, x, y and may include width, height, label, style; create_canvas_node requires "
        "board_id, node_type, label, x, y and may include width, height, style, payload; connect_nodes requires "
        "board_id, source_node_id, target_node_id and may include label, directed, routing, style. "
        "For a complete new BPMN diagram, use create_bpmn_process rather than generic model-object operations; it "
        "requires board_id, name, nodes, and edges. Each node requires key, node_type (bpmnStartEvent, bpmnTask, "
        "bpmnIntermediateEvent, bpmnEndEvent, bpmnGateway, bpmnDataObject, or bpmnAnnotation), label, x, and y, "
        "where coordinates are relative to the process container. Each edge requires source_key and target_key and "
        "may include label. Canvas coordinates are preferred anchors; the governed apply step may move newly created "
        "content to the nearest collision-free position. Never use create_model_object for an object_type beginning "
        "with bpmn. organize_board_folders requires folders and assignments; each folder requires key and name and may "
        "include existing_folder_id, parent_key, and sort_order; each assignment requires board_id and folder_key. "
        "organize_item_folders uses the same folder shape, with assignments containing item_id and folder_key. Use no other fields."
    )
    if chat_mode == "goal":
        return shared + proposal_contract + (
            " This is one turn of a persistent Goal. Report whether this turn made meaningful progress and the "
            "next action. Use objective_met only when the current project state proves the objective, include at "
            "least one evidence item whose project_state_ref identifies supplied current state, and return no "
            "proposal with objective_met. Use needs_input with a structured clarification instead of guessing or "
            "repeating a no-op. Always return plan as null."
        )
    return shared + proposal_contract + (
        " Act as an execution agent. The server validates and applies a supported proposal automatically, records "
        "an immutable project version, and offers the user a guarded undo afterward. Do not describe the proposal "
        "as awaiting review or approval. Return plan as null."
    )


@dataclass(frozen=True)
class ProviderRequestBudget:
    context_char_budget: int
    max_output_tokens: int
    estimated_fixed_input_tokens: int


def _counted_structured_output_target(
    run: dict[str, Any],
    *,
    input_tokens: int,
    initial_max_output_tokens: int,
) -> int:
    """Reclaim conservative input headroom after authoritative token counting.

    The first request build deliberately overestimates input. Release admission
    then counts the exact provider input before generation; use that count to
    restore the server-owned structured-output target without exceeding the
    run's credit envelope. The API reserves 64 metering tokens, so 128 leaves
    an additional fail-closed margin.
    """

    checkpoint = run.get("checkpoint") if isinstance(run.get("checkpoint"), dict) else {}
    try:
        requested = int(checkpoint.get("structured_output_max_tokens") or 0)
        credit_budget = int(run.get("credit_budget") or 0)
    except (TypeError, ValueError, OverflowError):
        return initial_max_output_tokens
    if requested <= 0 or credit_budget <= 0:
        return initial_max_output_tokens
    available = credit_budget * 1000 - input_tokens - 128
    target = min(6000, requested, available)
    if target < 256:
        raise ProviderExecutionError(
            "The counted provider input leaves no useful structured-output budget"
        )
    return target


def _estimated_text_tokens(text: str) -> int:
    # UTF-8 bytes / 3 intentionally overestimates typical English/code tokenization.
    return ceil(len(text.encode("utf-8")) / 3)


def _provider_request_budget(
    run: dict[str, Any],
    *,
    fixed_text: str,
    vision_attachments: Any,
) -> ProviderRequestBudget:
    try:
        credit_budget = int(run.get("credit_budget") or 25)
    except (TypeError, ValueError):
        credit_budget = 0
    total_tokens = max(0, credit_budget) * 1000
    attachment_text = ""
    if isinstance(vision_attachments, list):
        attachment_text = "".join(
            str(item.get("base64") or "")
            for item in vision_attachments[:3]
            if isinstance(item, dict)
        )
    fixed_input = _estimated_text_tokens(fixed_text + attachment_text) + 256
    safety_margin = 128
    minimum_output = 256
    if fixed_input + safety_margin + minimum_output > total_tokens:
        raise ProviderExecutionError(
            "The run credit budget is too small for the fixed provider prompt and requested attachments"
        )
    checkpoint = run.get("checkpoint") if isinstance(run.get("checkpoint"), dict) else {}
    requested_output = checkpoint.get("structured_output_max_tokens")
    try:
        requested_output_tokens = int(requested_output) if requested_output is not None else 0
    except (TypeError, ValueError):
        requested_output_tokens = 0
    # Specialist orchestration supplies a server-owned adaptive target. Other
    # provider entry points retain the conservative historical half-envelope
    # policy. Six thousand is the absolute per-response safety ceiling.
    preferred_output = (
        requested_output_tokens
        if requested_output_tokens > 0
        else min(4000, max(1000, total_tokens // 2))
    )
    available_output = total_tokens - fixed_input - safety_margin
    target_output = min(6000, preferred_output, available_output)
    if target_output < minimum_output:
        raise ProviderExecutionError(
            "The run credit budget is too small for a useful provider response"
        )
    context_tokens = max(0, total_tokens - fixed_input - safety_margin - target_output)
    return ProviderRequestBudget(
        context_char_budget=min(180_000, context_tokens * 3),
        max_output_tokens=target_output,
        estimated_fixed_input_tokens=fixed_input,
    )


def _bounded_json(value: Any, *, max_chars: int) -> str:
    text = json.dumps(value, sort_keys=True, default=str, separators=(",", ":"))
    encoded = text.encode("utf-8")
    if len(encoded) <= max_chars:
        return text
    suffix = b"\n[context truncated by worker input budget]"
    body = encoded[:max(0, max_chars - len(suffix))]
    return body.decode("utf-8", errors="ignore") + suffix.decode("ascii")


def _provider_target_authority(value: Any) -> str:
    """Keep mutation target IDs and CAS revisions outside truncatable context."""
    context = value if isinstance(value, dict) else {}
    project = context.get("project") if isinstance(context.get("project"), dict) else {}
    active_board = (
        context.get("active_board")
        if isinstance(context.get("active_board"), dict)
        else None
    )
    if active_board is None:
        snapshot = context.get("activeBoardSnapshot") or context.get("active_board_snapshot")
        if isinstance(snapshot, dict) and isinstance(snapshot.get("board"), dict):
            active_board = snapshot["board"]
    if active_board is None:
        boards = context.get("boards")
        active_board = (
            boards[0]
            if isinstance(boards, list) and boards and isinstance(boards[0], dict)
            else {}
        )
    authority = {
        "project": {
            key: project[key]
            for key in ("id", "name")
            if key in project
        },
        "active_board": {
            key: active_board[key]
            for key in ("id", "name", "revision")
            if key in active_board
        },
    }
    return json.dumps(authority, sort_keys=True, separators=(",", ":"), default=str)


def _safe_error(exc: Exception) -> str:
    if isinstance(exc, (ProviderExecutionError, AgentApiError)):
        return str(exc)[:1000]
    return f"{type(exc).__name__}: provider execution failed"


async def _run_main() -> None:
    settings.require_agent_worker_configuration()
    from .ai_provider_factory import DatabaseAgentProviderResolver

    worker_id = socket.gethostname()[:160]
    api = AgentApiClient(settings.agent_worker_api_url, settings.agent_worker_secret or "")
    provider = DatabaseAgentProviderResolver()
    worker = AgentWorker(
        api,
        provider,
        worker_id=worker_id,
        concurrency=settings.agent_worker_concurrency,
        poll_seconds=settings.agent_worker_poll_seconds,
        heartbeat_seconds=settings.agent_worker_heartbeat_seconds,
        lease_seconds=settings.agent_worker_lease_seconds,
    )
    loop = asyncio.get_running_loop()
    for name in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(name, worker.stop_event.set)
    await worker.run()


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the Costruct governed AI worker")
    parser.add_argument("--check", action="store_true", help="validate worker configuration and exit")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    if args.check:
        settings.require_agent_worker_configuration()
        return
    asyncio.run(_run_main())


if __name__ == "__main__":
    main()
