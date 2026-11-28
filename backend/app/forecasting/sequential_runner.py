"""Durable sequential forecasting runner for the Gemini one-step pipeline.

Each step requests exactly one future candle from the server-side Gemini
adapter, validates it with ForecastStepValidator before it can enter the next
step's context, persists it transactionally, and never holds a database
transaction open during a network call.
"""
from __future__ import annotations

import os
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from app.forecasting.forecast_validator import ForecastStepValidator, PredictedCandle
from app.forecasting.gemini_forecaster import (
    ForecastProviderError,
    ForecastUsage,
    GeminiForecaster,
    GeminiStepResult,
    PROMPT_VERSION,
    RESPONSE_SCHEMA_VERSION,
)
from app.forecasting.market_context import MarketContext
from app.forecasting.market_data_validation import _INTERVALS, parse_utc
from app.forecasting.repository import (
    ForecastJobRecord,
    ForecastJobRepository,
    ForecastStepRecord,
    TERMINAL_JOB_STATUSES,
)

# Conservative placeholder rate table for budget accounting (USD per 1M tokens).
_MODEL_PRICING_PER_MILLION: dict[str, tuple[float, float]] = {
    "gemini-3.8-flash": (0.15, 0.60),
    "gemini-3.6-flash": (0.15, 0.60),
}


class ForecastJobLimitError(ValueError):
    """Raised when a job request exceeds server-controlled limits or budgets."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class ForecastLimits:
    max_horizon: int = 6
    max_retries_per_step: int = 2
    job_ttl_seconds: int = 300
    lease_seconds: int = 60
    max_concurrent_jobs: int = 1
    max_tokens_per_job: int = 120_000
    daily_token_cap: int = 500_000
    daily_cost_cap_usd: float = 1.0

    @classmethod
    def from_env(cls) -> "ForecastLimits":
        max_horizon = min(12, max(1, int(os.getenv("FORECAST_MAX_HORIZON", "6"))))
        return cls(
            max_horizon=max_horizon,
            max_retries_per_step=max(0, min(5, int(os.getenv("FORECAST_MAX_RETRIES_PER_STEP", "2")))),
            job_ttl_seconds=max(30, min(3600, int(os.getenv("FORECAST_JOB_TTL_SECONDS", "300")))),
            lease_seconds=max(15, min(300, int(os.getenv("FORECAST_LEASE_SECONDS", "60")))),
            max_concurrent_jobs=max(1, min(5, int(os.getenv("FORECAST_MAX_CONCURRENT_JOBS", "1")))),
            max_tokens_per_job=max(1_000, int(os.getenv("FORECAST_MAX_TOKENS_PER_JOB", "120000"))),
            daily_token_cap=max(1_000, int(os.getenv("FORECAST_DAILY_TOKEN_CAP", "500000"))),
            daily_cost_cap_usd=max(0.01, float(os.getenv("FORECAST_DAILY_COST_CAP_USD", "1.0"))),
        )


def timeframe_timedelta(timeframe: str) -> timedelta:
    delta = _INTERVALS.get(timeframe)
    if delta is None:
        raise ValueError(f"Unsupported forecast timeframe: {timeframe}")
    return delta


def estimate_step_cost_usd(model: str, usage: ForecastUsage) -> float:
    input_rate, output_rate = _MODEL_PRICING_PER_MILLION.get(model, (0.50, 2.00))
    prompt_tokens = usage.prompt_tokens or 0
    output_tokens = (usage.output_tokens or 0) + (usage.thinking_tokens or 0)
    if prompt_tokens == 0 and output_tokens == 0 and usage.total_tokens:
        output_tokens = usage.total_tokens
    cost = (prompt_tokens * input_rate + output_tokens * output_rate) / 1_000_000.0
    return round(cost, 8)


def _step_record_to_prior_payload(step: ForecastStepRecord) -> dict[str, Any]:
    return {
        "step": step.step_index,
        "target_timestamp": step.target_timestamp,
        "open": step.open,
        "high": step.high,
        "low": step.low,
        "close": step.close,
        "volume": step.volume,
        "scenario_note": step.scenario_note,
    }


class SequentialForecastRunner:
    """Coordinate durable, crash-recoverable sequential one-step forecasting."""

    def __init__(
        self,
        *,
        repository: ForecastJobRepository,
        forecaster: GeminiForecaster,
        validator: ForecastStepValidator | None = None,
        limits: ForecastLimits | None = None,
        now_fn: Callable[[], datetime] | None = None,
    ):
        self.repository = repository
        self.forecaster = forecaster
        self.validator = validator or ForecastStepValidator()
        self.limits = limits or ForecastLimits.from_env()
        self._now_fn = now_fn or (lambda: datetime.now(timezone.utc))

    def create_job(
        self,
        *,
        owner_id: str,
        idempotency_key: str,
        context: MarketContext,
        horizon: int,
    ) -> tuple[ForecastJobRecord, bool]:
        """Validate server-side guardrails and create or reuse an idempotent job."""
        if not idempotency_key.strip():
            raise ForecastJobLimitError("INVALID_IDEMPOTENCY_KEY", "Idempotency key is required.")
        if horizon < 1 or horizon > self.limits.max_horizon:
            raise ForecastJobLimitError(
                "HORIZON_LIMIT_EXCEEDED",
                f"Horizon must be between 1 and {self.limits.max_horizon}.",
            )

        now = self._now_fn()
        existing = self.repository.create_or_get_job(
            owner_id=owner_id,
            idempotency_key=idempotency_key.strip(),
            context=context,
            horizon=horizon,
            model_alias="gemini-flash",
            model_version=self.forecaster.model,
            prompt_version=PROMPT_VERSION,
            response_schema_version=RESPONSE_SCHEMA_VERSION,
            ttl_seconds=self.limits.job_ttl_seconds,
            now=now,
        )
        job, created = existing
        if not created:
            return job, False

        # Enforce concurrency and daily budget limits on newly created jobs.
        # Note: subtract 1 because the newly inserted QUEUED job is already counted.
        active_count = self.repository.count_active_jobs(owner_id=owner_id)
        if active_count > self.limits.max_concurrent_jobs:
            self.repository.finalize_job(
                job.id,
                status="FAILED",
                error_code="CONCURRENCY_LIMIT_EXCEEDED",
                terminal_reason="Maximum concurrent forecast jobs reached.",
                now=now,
            )
            raise ForecastJobLimitError(
                "CONCURRENCY_LIMIT_EXCEEDED",
                "Maximum concurrent forecast jobs reached.",
            )

        daily_tokens, daily_cost = self.repository.get_daily_usage(day_utc=now)
        if daily_tokens >= self.limits.daily_token_cap or daily_cost >= self.limits.daily_cost_cap_usd:
            self.repository.finalize_job(
                job.id,
                status="FAILED",
                error_code="DAILY_BUDGET_EXCEEDED",
                terminal_reason="Daily forecast budget cap reached.",
                now=now,
            )
            raise ForecastJobLimitError(
                "DAILY_BUDGET_EXCEEDED",
                "Daily forecast budget cap reached.",
            )

        return job, True

    def cancel_job(self, job_id: str, *, owner_id: str) -> ForecastJobRecord | None:
        return self.repository.request_cancel(job_id, owner_id=owner_id, now=self._now_fn())

    def recover_stale_jobs(self) -> list[ForecastJobRecord]:
        """Finalize expired jobs and return lease-expired RUNNING jobs eligible for reclaim."""
        now = self._now_fn()
        stale = self.repository.list_stale_or_expired_jobs(now=now)
        reclaimable: list[ForecastJobRecord] = []
        for job in stale:
            if parse_utc(job.expires_at) <= now:
                terminal_status = "PARTIAL" if job.completed_steps > 0 else "EXPIRED"
                self.repository.finalize_job(
                    job.id,
                    status=terminal_status,
                    error_code="JOB_EXPIRED",
                    terminal_reason="Job deadline elapsed before completion.",
                    now=now,
                )
            elif job.status == "RUNNING":
                reclaimable.append(job)
        return reclaimable

    async def run_job(
        self,
        job_id: str,
        *,
        worker_id: str | None = None,
    ) -> ForecastJobRecord:
        """Execute remaining steps for a job under a durable lease."""
        active_worker = worker_id or f"worker_{uuid.uuid4().hex[:12]}"
        now = self._now_fn()
        claimed = self.repository.claim_job(
            job_id,
            worker_id=active_worker,
            lease_seconds=self.limits.lease_seconds,
            now=now,
            expected_worker_id=active_worker,
        )
        if claimed is None:
            existing = self.repository.get_job(job_id)
            if existing is None:
                raise KeyError(f"Forecast job {job_id} not found.")
            return existing

        context = self.repository.get_input_context(claimed.input_id)
        origin = parse_utc(claimed.forecast_origin)
        step_delta = timeframe_timedelta(claimed.timeframe)

        while True:
            current_job = self.repository.get_job(job_id)
            assert current_job is not None
            if current_job.status in TERMINAL_JOB_STATUSES:
                return current_job
            if current_job.lease_owner != active_worker:
                return current_job

            now = self._now_fn()
            if current_job.cancel_requested:
                status = "PARTIAL" if current_job.completed_steps > 0 else "CANCELLED"
                return self.repository.finalize_job(
                    job_id,
                    status=status,
                    error_code=None,
                    terminal_reason="USER_CANCELLED",
                    now=now,
                    expected_worker_id=active_worker,
                )

            if parse_utc(current_job.expires_at) <= now:
                status = "PARTIAL" if current_job.completed_steps > 0 else "EXPIRED"
                return self.repository.finalize_job(
                    job_id,
                    status=status,
                    error_code="JOB_EXPIRED",
                    terminal_reason="Job deadline elapsed.",
                    now=now,
                    expected_worker_id=active_worker,
                )

            if current_job.total_tokens >= self.limits.max_tokens_per_job:
                status = "PARTIAL" if current_job.completed_steps > 0 else "FAILED"
                return self.repository.finalize_job(
                    job_id,
                    status=status,
                    error_code="JOB_TOKEN_BUDGET_EXCEEDED",
                    terminal_reason="Per-job token ceiling reached.",
                    now=now,
                    expected_worker_id=active_worker,
                )

            daily_tokens, daily_cost = self.repository.get_daily_usage(day_utc=now)
            if daily_tokens >= self.limits.daily_token_cap or daily_cost >= self.limits.daily_cost_cap_usd:
                status = "PARTIAL" if current_job.completed_steps > 0 else "FAILED"
                return self.repository.finalize_job(
                    job_id,
                    status=status,
                    error_code="DAILY_BUDGET_EXCEEDED",
                    terminal_reason="Daily forecast budget cap reached.",
                    now=now,
                    expected_worker_id=active_worker,
                )

            persisted_steps = self.repository.list_steps(job_id)
            next_step_index = len(persisted_steps) + 1
            if next_step_index > current_job.horizon:
                return self.repository.finalize_job(
                    job_id,
                    status="SUCCEEDED",
                    error_code=None,
                    terminal_reason="HORIZON_COMPLETE",
                    now=now,
                    expected_worker_id=active_worker,
                )

            prior_payload = [_step_record_to_prior_payload(s) for s in persisted_steps]
            target_ts = origin + (step_delta * next_step_index)

            self.repository.renew_lease(
                job_id,
                worker_id=active_worker,
                lease_seconds=self.limits.lease_seconds,
                now=now,
                expected_worker_id=active_worker,
            )

            step_result, failure_code = await self._execute_step_with_retries(
                job=current_job,
                worker_id=active_worker,
                context=context,
                step_index=next_step_index,
                target_timestamp=target_ts,
                prior_payload=prior_payload,
            )
            if step_result is None:
                cancelled = failure_code == "USER_CANCELLED"
                status = (
                    "PARTIAL" if len(persisted_steps) > 0 else "CANCELLED"
                ) if cancelled else (
                    "PARTIAL" if len(persisted_steps) > 0 else "FAILED"
                )
                return self.repository.finalize_job(
                    job_id,
                    status=status,
                    error_code=None if cancelled else (failure_code or "FORECAST_STEP_FAILED"),
                    terminal_reason="USER_CANCELLED" if cancelled else f"Stopped at step {next_step_index}.",
                    now=self._now_fn(),
                    expected_worker_id=active_worker,
                )

            try:
                predicted_candle: PredictedCandle = self.validator.validate(
                    step_result.candidate,
                    job_id=job_id,
                    expected_step=next_step_index,
                    symbol=current_job.symbol,
                    provider=current_job.provider,
                    timeframe=current_job.timeframe,
                    forecast_origin=origin,
                    target_timestamp=target_ts,
                    model_alias=current_job.model_alias,
                    model_version=step_result.model,
                    prompt_version=step_result.prompt_version,
                    schema_version=step_result.schema_version,
                    created_at=self._now_fn(),
                )
            except ValueError:
                self.repository.record_step_attempt(
                    job_id=job_id,
                    step_index=next_step_index,
                    attempt_number=1,
                    outcome="INVALID_OUTPUT",
                    error_code="INVALID_CANDLE_INVARIANTS",
                    request_id=step_result.request_id,
                    latency_ms=step_result.latency_ms,
                    now=self._now_fn(),
                    expected_worker_id=active_worker,
                )
                status = "PARTIAL" if len(persisted_steps) > 0 else "FAILED"
                return self.repository.finalize_job(
                    job_id,
                    status=status,
                    error_code="INVALID_CANDLE_INVARIANTS",
                    terminal_reason=f"Candidate failed OHLC validation at step {next_step_index}.",
                    now=self._now_fn(),
                    expected_worker_id=active_worker,
                )

            step_cost = estimate_step_cost_usd(step_result.model, step_result.usage)
            self.repository.save_step_and_advance(
                job_id=job_id,
                worker_id=active_worker,
                candle=predicted_candle,
                latency_ms=step_result.latency_ms,
                request_id=step_result.request_id,
                prompt_tokens=step_result.usage.prompt_tokens,
                output_tokens=step_result.usage.output_tokens,
                thinking_tokens=step_result.usage.thinking_tokens,
                total_tokens=step_result.usage.total_tokens,
                estimated_cost_usd=step_cost,
                lease_seconds=self.limits.lease_seconds,
                now=self._now_fn(),
                expected_worker_id=active_worker,
            )

    async def _execute_step_with_retries(
        self,
        *,
        job: ForecastJobRecord,
        worker_id: str,
        context: MarketContext,
        step_index: int,
        target_timestamp: datetime,
        prior_payload: list[dict[str, Any]],
    ) -> tuple[GeminiStepResult | None, str | None]:
        max_attempts = 1 + self.limits.max_retries_per_step
        last_error_code: str | None = None
        for attempt in range(1, max_attempts + 1):
            refreshed = self.repository.get_job(job.id)
            if refreshed is not None and refreshed.cancel_requested:
                return None, "USER_CANCELLED"

            self.repository.record_step_attempt(
                job_id=job.id,
                step_index=step_index,
                attempt_number=attempt,
                outcome="STARTED",
                now=self._now_fn(),
            )
            try:
                result = await self.forecaster.predict_one_step(
                    context=context,
                    step_index=step_index,
                    horizon=job.horizon,
                    target_timestamp=target_timestamp,
                    prior_predicted_steps=prior_payload,
                    model=job.model_version,
                )
                self.repository.record_step_attempt(
                    job_id=job.id,
                    step_index=step_index,
                    attempt_number=attempt,
                    outcome="SUCCEEDED",
                    request_id=result.request_id,
                    latency_ms=result.latency_ms,
                    now=self._now_fn(),
                )
                return result, None
            except ForecastProviderError as exc:
                last_error_code = exc.code
                self.repository.record_step_attempt(
                    job_id=job.id,
                    step_index=step_index,
                    attempt_number=attempt,
                    outcome="PROVIDER_ERROR",
                    error_code=exc.code,
                    now=self._now_fn(),
                )
                if not exc.retryable or attempt >= max_attempts:
                    return None, exc.code
                self.repository.increment_retry_count(job.id, worker_id=worker_id, now=self._now_fn())
        return None, last_error_code
