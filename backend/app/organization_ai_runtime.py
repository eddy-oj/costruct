"""Agent-provider adapters for organisation-owned Gemini, Azure, and custom endpoints."""

from __future__ import annotations

import json
from typing import Any
from uuid import uuid4

import httpx

from .agent_worker import (
    HeartbeatCallback,
    ProviderExecutionError,
    ProviderResult,
    _anthropic_result_json_schema,
    _bounded_json,
    _chat_mode,
    _developer_instructions,
    _normalized_result,
    _proposal_from_parsed,
    _provider_request_budget,
)
from .organization_ai import _chat_completions_url
from .outbound_ai_urls import bounded_ai_request, enforce_response_size, validate_outbound_ai_endpoint


class OpenAICompatibleChatProvider:
    def __init__(
        self,
        *,
        provider: str,
        api_key: str,
        endpoint_url: str,
        model_name: str,
        timeout_seconds: int,
        reasoning_effort: str | None = None,
        allowed_hosts: tuple[str, ...] = (),
        allowed_cidrs: tuple[str, ...] = (),
        credential_binding: str = "",
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.name = provider
        self.model_name = model_name
        self.reasoning_effort = reasoning_effort
        self.endpoint_url = endpoint_url
        self.allowed_hosts = allowed_hosts
        self.allowed_cidrs = allowed_cidrs
        self.credential_binding = credential_binding
        self.azure = provider == "azure_openai"
        headers = {"content-type": "application/json"}
        if self.azure:
            headers["api-key"] = api_key
        elif api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        self._owns_client = client is None
        self.client = client or httpx.AsyncClient(
            headers=headers,
            timeout=httpx.Timeout(timeout_seconds, connect=10),
            follow_redirects=False,
            trust_env=False,
        )

    async def execute(self, lease: dict[str, Any], heartbeat: HeartbeatCallback) -> ProviderResult:
        run = lease["run"]
        model_name = str(run.get("model_name") or self.model_name).strip()
        endpoint = validate_outbound_ai_endpoint(
            self.endpoint_url,
            allowed_hosts=self.allowed_hosts,
            allowed_cidrs=self.allowed_cidrs,
        )
        await heartbeat({"phase": "provider", "status": "requesting"}, 20, "Provider request started")
        try:
            response = await bounded_ai_request(
                self.client,
                "POST",
                _chat_completions_url(endpoint, azure=self.azure),
                json=self._request_payload(lease, model_name=model_name),
            )
        except httpx.TimeoutException as error:
            raise ProviderExecutionError(f"{self.name} request timed out") from error
        except httpx.HTTPError as error:
            raise ProviderExecutionError(f"{self.name} transport request failed") from error
        except ValueError as error:
            raise ProviderExecutionError(f"{self.name} returned an invalid or oversized response") from error
        try:
            enforce_response_size(response.content)
        except ValueError as error:
            raise ProviderExecutionError(f"{self.name} returned an oversized response") from error
        if not response.is_success:
            raise ProviderExecutionError(
                f"{self.name} returned HTTP {response.status_code}"
            )
        try:
            data = response.json()
        except ValueError as error:
            raise ProviderExecutionError(f"{self.name} returned invalid JSON") from error
        response_id = str(data.get("id") or response.headers.get("x-request-id") or f"generated-{uuid4()}")
        choices = data.get("choices") or []
        content = choices[0].get("message", {}).get("content", "") if choices and isinstance(choices[0], dict) else ""
        parsed = _parse_json_object(content, provider=self.name)
        usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        prompt_details = usage.get("prompt_tokens_details") if isinstance(usage.get("prompt_tokens_details"), dict) else {}
        usage_report = {
            "provider": self.name,
            "model_name": str(data.get("model") or model_name),
            "provider_request_id": response_id,
            "input_tokens": max(0, int(usage.get("prompt_tokens") or 0)),
            "output_tokens": max(0, int(usage.get("completion_tokens") or 0)),
            "cached_input_tokens": max(0, int(prompt_details.get("cached_tokens") or 0)),
            "cache_creation_input_tokens": 0,
            "cache_creation_5m_input_tokens": 0,
            "cache_creation_1h_input_tokens": 0,
        }
        usage_reports = [usage_report] if usage_report["input_tokens"] + usage_report["output_tokens"] > 0 else []
        await heartbeat({"phase": "provider", "provider_response_id": response_id, "status": "completed"}, 80, "Provider response completed")
        proposal = _proposal_from_parsed(parsed, provider=self.name, run_id=str(run["id"]), attempt=int(run.get("attempt") or 0))
        normalized = _normalized_result(parsed, response_id=response_id, chat_mode=_chat_mode(run))
        if normalized.get("goal_status") == "objective_met" and proposal is not None:
            raise ProviderExecutionError("A completed Goal response cannot also contain a proposal", usage_reports=usage_reports)
        return ProviderResult(result=normalized, proposal=proposal, usage_reports=usage_reports)

    def _request_payload(self, lease: dict[str, Any], *, model_name: str) -> dict[str, Any]:
        run = lease["run"]
        mode = _chat_mode(run)
        checkpoint = run.get("checkpoint") if isinstance(run.get("checkpoint"), dict) else {}
        developer = _developer_instructions(mode, specialist_domain=str(checkpoint.get("specialist_domain") or "").strip())
        prefix = f"Task title: {run['title']}\n\nInstructions:\n{run['instructions']}\n\nProject context JSON:\n"
        budget = _provider_request_budget(run, fixed_text=developer + prefix, vision_attachments=lease.get("vision_attachments", []))
        context = _bounded_json(lease.get("project_context", {}), max_chars=budget.context_char_budget)
        user_content: list[dict[str, Any]] = [{"type": "text", "text": prefix + context}]
        for attachment in lease.get("vision_attachments", [])[:3]:
            if not isinstance(attachment, dict) or not attachment.get("base64") or not attachment.get("media_type"):
                continue
            user_content.append({"type": "image_url", "image_url": {"url": f"data:{attachment['media_type']};base64,{attachment['base64']}"}})
        payload: dict[str, Any] = {
            "model": model_name,
            "messages": [
                {"role": "system", "content": developer},
                {"role": "user", "content": user_content},
            ],
            "max_tokens": budget.max_output_tokens,
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "costruct_result", "strict": True, "schema": _anthropic_result_json_schema(mode)},
            },
        }
        effort = str(run.get("reasoning_effort") or self.reasoning_effort or "").strip()
        if effort:
            payload["reasoning_effort"] = effort
        return payload

    async def acknowledge(self, _result: ProviderResult) -> None:
        return None

    async def close(self) -> None:
        if self._owns_client:
            await self.client.aclose()


class GeminiGenerateContentProvider:
    name = "google_gemini"

    def __init__(
        self,
        api_key: str,
        model_name: str,
        *,
        timeout_seconds: int,
        reasoning_effort: str | None = None,
        credential_binding: str = "",
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.model_name = model_name
        self.reasoning_effort = reasoning_effort
        self.credential_binding = credential_binding
        self._owns_client = client is None
        self.client = client or httpx.AsyncClient(
            base_url="https://generativelanguage.googleapis.com/v1beta",
            headers={"x-goog-api-key": api_key, "content-type": "application/json"},
            timeout=httpx.Timeout(timeout_seconds, connect=10),
            follow_redirects=False,
            trust_env=False,
        )

    async def execute(self, lease: dict[str, Any], heartbeat: HeartbeatCallback) -> ProviderResult:
        run = lease["run"]
        model_name = str(run.get("model_name") or self.model_name).strip()
        await heartbeat({"phase": "provider", "status": "requesting"}, 20, "Provider request started")
        try:
            response = await bounded_ai_request(
                self.client,
                "POST",
                f"/models/{model_name}:generateContent",
                json=self._request_payload(lease),
            )
        except httpx.TimeoutException as error:
            raise ProviderExecutionError("Google Gemini request timed out") from error
        except httpx.HTTPError as error:
            raise ProviderExecutionError("Google Gemini transport request failed") from error
        except ValueError as error:
            raise ProviderExecutionError("Google Gemini returned an invalid or oversized response") from error
        try:
            enforce_response_size(response.content)
        except ValueError as error:
            raise ProviderExecutionError("Google Gemini returned an oversized response") from error
        if not response.is_success:
            raise ProviderExecutionError(f"Google Gemini returned HTTP {response.status_code}")
        try:
            data = response.json()
        except ValueError as error:
            raise ProviderExecutionError("Google Gemini returned invalid JSON") from error
        response_id = str(response.headers.get("x-request-id") or data.get("responseId") or f"generated-{uuid4()}")
        candidates = data.get("candidates") or []
        parts = candidates[0].get("content", {}).get("parts", []) if candidates and isinstance(candidates[0], dict) else []
        content = next((part.get("text") for part in parts if isinstance(part, dict) and part.get("text")), "")
        parsed = _parse_json_object(content, provider=self.name)
        usage = data.get("usageMetadata") if isinstance(data.get("usageMetadata"), dict) else {}
        usage_report = {
            "provider": self.name,
            "model_name": model_name,
            "provider_request_id": response_id,
            "input_tokens": max(0, int(usage.get("promptTokenCount") or 0)),
            "output_tokens": max(0, int(usage.get("candidatesTokenCount") or 0)),
            "cached_input_tokens": max(0, int(usage.get("cachedContentTokenCount") or 0)),
            "cache_creation_input_tokens": 0,
            "cache_creation_5m_input_tokens": 0,
            "cache_creation_1h_input_tokens": 0,
        }
        usage_reports = [usage_report] if usage_report["input_tokens"] + usage_report["output_tokens"] > 0 else []
        await heartbeat({"phase": "provider", "provider_response_id": response_id, "status": "completed"}, 80, "Provider response completed")
        proposal = _proposal_from_parsed(parsed, provider=self.name, run_id=str(run["id"]), attempt=int(run.get("attempt") or 0))
        normalized = _normalized_result(parsed, response_id=response_id, chat_mode=_chat_mode(run))
        if normalized.get("goal_status") == "objective_met" and proposal is not None:
            raise ProviderExecutionError("A completed Goal response cannot also contain a proposal", usage_reports=usage_reports)
        return ProviderResult(result=normalized, proposal=proposal, usage_reports=usage_reports)

    def _request_payload(self, lease: dict[str, Any]) -> dict[str, Any]:
        run = lease["run"]
        mode = _chat_mode(run)
        checkpoint = run.get("checkpoint") if isinstance(run.get("checkpoint"), dict) else {}
        developer = _developer_instructions(mode, specialist_domain=str(checkpoint.get("specialist_domain") or "").strip())
        prefix = f"Task title: {run['title']}\n\nInstructions:\n{run['instructions']}\n\nProject context JSON:\n"
        budget = _provider_request_budget(run, fixed_text=developer + prefix, vision_attachments=lease.get("vision_attachments", []))
        context = _bounded_json(lease.get("project_context", {}), max_chars=budget.context_char_budget)
        parts: list[dict[str, Any]] = [{"text": prefix + context}]
        for attachment in lease.get("vision_attachments", [])[:3]:
            if isinstance(attachment, dict) and attachment.get("base64") and attachment.get("media_type"):
                parts.append({"inlineData": {"mimeType": attachment["media_type"], "data": attachment["base64"]}})
        return {
            "systemInstruction": {"parts": [{"text": developer}]},
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": {
                "responseMimeType": "application/json",
                "responseJsonSchema": _anthropic_result_json_schema(mode),
                "maxOutputTokens": budget.max_output_tokens,
            },
        }

    async def acknowledge(self, _result: ProviderResult) -> None:
        return None

    async def close(self) -> None:
        if self._owns_client:
            await self.client.aclose()


def _parse_json_object(value: Any, *, provider: str) -> dict[str, Any]:
    try:
        parsed = json.loads(str(value or ""))
    except json.JSONDecodeError as error:
        raise ProviderExecutionError(f"{provider} returned invalid structured output") from error
    if not isinstance(parsed, dict):
        raise ProviderExecutionError(f"{provider} returned no structured output object")
    return parsed
