from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.schemas import AgentUsageReport


REPOSITORY_ROOT = Path(__file__).resolve().parents[2]


def test_runner_wires_pre_call_caps_and_preserves_terra_luna_boundary() -> None:
    runner = (REPOSITORY_ROOT / "frontend/scripts/run-real-ai-e2e.mjs").read_text()
    bootstrap = (REPOSITORY_ROOT / "backend/scripts/prepare_real_ai_e2e.py").read_text()
    journey = (REPOSITORY_ROOT / "frontend/e2e-real/ai-modes.spec.ts").read_text()
    for name in (
        "REAL_AI_RELEASE_GATE_PROJECT_ID",
        "REAL_AI_RELEASE_MAX_PROVIDER_CALLS",
        "REAL_AI_RELEASE_MAX_PROVIDER_TOKEN_COUNT_CALLS",
        "REAL_AI_RELEASE_MAX_ORDINARY_CREDITS",
        "REAL_AI_RELEASE_MAX_SUITE_CREDITS",
        "REAL_AI_RELEASE_MAX_GOAL_CREDITS",
        "REAL_AI_RELEASE_MAX_COST_USD",
    ):
        assert name in runner
    assert 'PLATFORM_DEFAULT_MODEL = "gpt-5.6-terra"' in bootstrap
    assert 'PLATFORM_DEFAULT_DEPTH = "medium"' in bootstrap
    assert 'ACCEPTANCE_MODEL = "gpt-5.6-luna"' in bootstrap
    assert 'ACCEPTANCE_DEPTH = "low"' in bootstrap
    assert 'REAL_AI_GOAL_CREDIT_CAP", "10"' in bootstrap
    assert "chooseControlOption(page, 'AI model', /Luna/i)" in journey
    assert "chooseControlOption(page, 'Depth', /^low$/i)" in journey
    assert "positive_cost_record_count" in journey
    assert "recorded_provider_cost_usd" in journey
    assert "provider_call_admissions" in journey
    assert "provider_call_admissions" in runner
    assert "provider_token_count_control_calls" in journey
    assert "provider_token_count_control_calls" in runner
    assert "not.toHaveURL(/\\/login" in journey
    assert "getByLabel('Password')).toHaveCount(0)" in journey
    worker = (REPOSITORY_ROOT / "backend/app/agent_worker.py").read_text()
    release_api = (REPOSITORY_ROOT / "backend/app/routers/agent_runs.py").read_text()
    assert '"/responses/input_tokens"' in worker
    assert "_openai_prepared_request" in worker
    assert "real_ai_release_preparation_stale" in release_api
    assert "real_ai_release_usage_exceeds_admission" in release_api


def test_real_ai_provider_preflight_is_non_generative_and_secret_safe(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    bootstrap_path = REPOSITORY_ROOT / "backend/scripts/prepare_real_ai_e2e.py"
    spec = importlib.util.spec_from_file_location("prepare_real_ai_e2e_test", bootstrap_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    credential = "sk-proj-test-provider-secret-value"
    credential_file = tmp_path / "provider.env"
    credential_file.write_text(f"OPENAI_API_KEY={credential}\n", encoding="utf-8")
    monkeypatch.setenv("REAL_AI_OPENAI_ENV_FILE", str(credential_file))
    observed: dict[str, str] = {}

    class Response:
        headers = {"x-request-id": "request-preflight-safe"}

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self, limit: int) -> bytes:
            assert limit == 64 * 1024
            return json.dumps({"id": module.ACCEPTANCE_MODEL}).encode()

    def fake_urlopen(request, *, timeout: int):
        observed["url"] = request.full_url
        observed["authorization"] = request.get_header("Authorization")
        observed["method"] = request.get_method()
        assert timeout == 15
        return Response()

    monkeypatch.setattr(module.urllib.request, "urlopen", fake_urlopen)
    module.check_provider_credential()

    assert observed == {
        "url": f"https://api.openai.com/v1/models/{module.ACCEPTANCE_MODEL}",
        "authorization": f"Bearer {credential}",
        "method": "GET",
    }
    output = capsys.readouterr().out
    assert credential not in output
    assert json.loads(output) == {
        "provider": "openai",
        "model": module.ACCEPTANCE_MODEL,
        "request_id": "request-preflight-safe",
        "generation_performed": False,
    }

    runner = (REPOSITORY_ROOT / "frontend/scripts/run-real-ai-e2e.mjs").read_text()
    assert runner.index("'provider-preflight'") < runner.index("['-m', 'alembic', 'upgrade', 'head']")


def test_real_ai_journey_fails_fast_on_terminal_provider_failure_and_has_suite_headroom() -> None:
    journey = (REPOSITORY_ROOT / "frontend/e2e-real/ai-modes.spec.ts").read_text()
    playwright = (REPOSITORY_ROOT / "frontend/playwright.real-ai.config.ts").read_text()

    assert "AI run did not reach a terminal state" in journey
    assert "/Complete|Failed|Cancelled|Rejected/i" in journey
    assert "if (/Failed|Cancelled|Rejected/i.test(creditText))" in journey
    assert "throw new Error(`AI run reached ${creditText" in journey
    assert "timeout: 30 * 60_000" in playwright


@pytest.mark.parametrize("field", ["provider", "model_name", "provider_request_id"])
def test_billable_usage_identity_fields_reject_whitespace(field: str) -> None:
    values = {
        "provider": "openai",
        "model_name": "gpt-5.6-luna",
        "provider_request_id": "response-positive",
        "input_tokens": 1,
    }
    values[field] = "   "
    with pytest.raises(ValidationError, match="cannot be blank"):
        AgentUsageReport(**values)
