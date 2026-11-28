"""Render-side client for the private Vercel Gemini one-step function.

The Gemini API key remains in Vercel environment variables. Render receives
only a service-to-service token and never calls the Gemini provider directly.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import httpx

from app.forecasting.forecast_validator import ForecastStepCandidate
from app.forecasting.response_decoder import (
    ForecastResponseDecodeError,
    ForecastResponseDecoder,
)

ALLOWED_MODELS = ("gemini-3.8-flash", "gemini-3.6-flash")
PROMPT_VERSION = "gemini-forecast-step.v1"
RESPONSE_SCHEMA_VERSION = "forecast-step.v1"


class ForecastProviderError(RuntimeError):
    """Sanitized provider failure with retry guidance."""

    def __init__(self, code: str, *, retryable: bool = False):
        super().__init__(code)
        self.code = code
        self.retryable = retryable


@dataclass(frozen=True)
class ForecastUsage:
    prompt_tokens: int | None = None
    output_tokens: int | None = None
    thinking_tokens: int | None = None
    total_tokens: int | None = None


@dataclass(frozen=True)
class GeminiStepResult:
    candidate: ForecastStepCandidate
    model: str
    prompt_version: str
    schema_version: str
    latency_ms: int
    request_id: str | None
    usage: ForecastUsage


class GeminiForecaster:
    """Make one bounded Gemini step request through the Vercel function."""

    def __init__(
        self,
        *,
        function_url: str | None = None,
        service_token: str | None = None,
        enabled: bool | None = None,
        model: str | None = None,
        timeout_seconds: float | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self.function_url = (
            function_url if function_url is not None
            else os.getenv("FORECAST_GEMINI_FUNCTION_URL", "").strip()
        )
        self.service_token = (
            service_token if service_token is not None
            else os.getenv("FORECAST_GEMINI_SERVICE_TOKEN", "").strip()
        )
        self.enabled = (
            enabled if enabled is not None
            else os.getenv("FORECAST_GEMINI_ENABLED", "false").strip().lower() == "true"
        )
        self.model = (
            model if model is not None
            else os.getenv("FORECAST_GEMINI_MODEL", "gemini-3.8-flash").strip()
        )
        self.timeout_seconds = (
            timeout_seconds if timeout_seconds is not None
            else float(os.getenv("FORECAST_GEMINI_TIMEOUT_SECONDS", "50"))
        )
        self.transport = transport
        self.decoder = ForecastResponseDecoder()

        if self.model not in ALLOWED_MODELS:
            raise ValueError("FORECAST_GEMINI_MODEL is not in the server-side model allowlist.")
        if not 1 <= self.timeout_seconds <= 55:
            raise ValueError("Forecast Gemini timeout must be between 1 and 55 seconds.")

    async def predict_one_step(
        self,
        *,
        context: Any,
        step_index: int,
        horizon: int,
        target_timestamp: datetime,
        prior_predicted_steps: list[dict[str, Any]] | None = None,
        model: str | None = None,
    ) -> GeminiStepResult:
        if not self.enabled:
            raise ForecastProviderError("FORECAST_DISABLED")
        if not self.function_url.startswith("https://") or not self.service_token:
            raise ForecastProviderError("FORECAST_PROVIDER_NOT_CONFIGURED")
        selected_model = model or self.model
        if selected_model not in ALLOWED_MODELS:
            raise ForecastProviderError("MODEL_NOT_ALLOWED")
        if not 1 <= step_index <= horizon <= 12:
            raise ForecastProviderError("INVALID_HORIZON")
        if target_timestamp.tzinfo is None:
            raise ForecastProviderError("INVALID_TARGET_TIMESTAMP")

        if hasattr(context, "model_dump"):
            context_payload = context.model_dump(mode="json")
        elif isinstance(context, dict):
            context_payload = context
        else:
            raise ForecastProviderError("INVALID_CONTEXT")
        prior = prior_predicted_steps or []
        if len(prior) != step_index - 1:
            raise ForecastProviderError("INVALID_PRIOR_STEPS")

        payload = {
            "context": context_payload,
            "step": step_index,
            "horizon": horizon,
            "target_timestamp": target_timestamp.isoformat(),
            "prior_predicted_steps": prior,
            "model": selected_model,
        }
        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(self.timeout_seconds, connect=min(8.0, self.timeout_seconds)),
                transport=self.transport,
            ) as client:
                response = await client.post(
                    self.function_url,
                    headers={
                        "Authorization": f"Bearer {self.service_token}",
                        "Content-Type": "application/json",
                    },
                    json=payload,
                )
        except httpx.TimeoutException as exc:
            raise ForecastProviderError("FORECAST_FUNCTION_TIMEOUT", retryable=True) from exc
        except httpx.HTTPError as exc:
            raise ForecastProviderError("FORECAST_FUNCTION_UNAVAILABLE", retryable=True) from exc

        if response.status_code == 401:
            raise ForecastProviderError("FORECAST_FUNCTION_UNAUTHORIZED")
        if response.status_code == 429:
            raise ForecastProviderError("GEMINI_RATE_LIMITED", retryable=True)
        if response.status_code in (502, 503, 504):
            try:
                code = response.json().get("error", "GEMINI_UPSTREAM_ERROR")
            except ValueError:
                code = "GEMINI_UPSTREAM_ERROR"
            raise ForecastProviderError(code, retryable=response.status_code in (503, 504))
        if response.status_code >= 400:
            raise ForecastProviderError("FORECAST_FUNCTION_REJECTED")

        try:
            data = response.json()
        except ValueError as exc:
            raise ForecastProviderError("FORECAST_FUNCTION_INVALID_RESPONSE") from exc
        if not isinstance(data, dict) or data.get("model") != selected_model:
            raise ForecastProviderError("FORECAST_FUNCTION_INVALID_RESPONSE")
        response_text = data.get("response_text")
        if not isinstance(response_text, str):
            raise ForecastProviderError("FORECAST_FUNCTION_INVALID_RESPONSE")
        try:
            candidate = self.decoder.decode(response_text)
        except ForecastResponseDecodeError as exc:
            raise ForecastProviderError("GEMINI_INVALID_CANDIDATE") from exc
        if candidate.step != step_index:
            raise ForecastProviderError("GEMINI_STEP_MISMATCH")

        usage_data = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        usage = ForecastUsage(
            prompt_tokens=_optional_nonnegative_int(usage_data.get("prompt_tokens")),
            output_tokens=_optional_nonnegative_int(usage_data.get("output_tokens")),
            thinking_tokens=_optional_nonnegative_int(usage_data.get("thinking_tokens")),
            total_tokens=_optional_nonnegative_int(usage_data.get("total_tokens")),
        )
        latency = data.get("latency_ms")
        if not isinstance(latency, int) or latency < 0:
            raise ForecastProviderError("FORECAST_FUNCTION_INVALID_RESPONSE")
        request_id = data.get("request_id")
        return GeminiStepResult(
            candidate=candidate,
            model=selected_model,
            prompt_version=PROMPT_VERSION,
            schema_version=RESPONSE_SCHEMA_VERSION,
            latency_ms=latency,
            request_id=request_id if isinstance(request_id, str) else None,
            usage=usage,
        )


def _optional_nonnegative_int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None
