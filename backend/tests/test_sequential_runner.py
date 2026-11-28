"""Tests for M4 durable sequential forecast runner and PostgreSQL repository."""
from __future__ import annotations

import os
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import httpx
import psycopg

from app.forecasting.forecast_validator import ForecastStepCandidate
from app.forecasting.gemini_forecaster import (
    ForecastProviderError,
    ForecastUsage,
    GeminiForecaster,
    GeminiStepResult,
    PROMPT_VERSION,
    RESPONSE_SCHEMA_VERSION,
)
from app.forecasting.market_context import MarketContextEncoder
from app.forecasting.market_data_validation import CanonicalCandle
from app.forecasting.repository import ForecastJobRepository
from app.forecasting.sequential_runner import (
    ForecastJobLimitError,
    ForecastLimits,
    SequentialForecastRunner,
)


def _sample_context():
    origin = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)
    candles = []
    for idx in range(5):
        start = origin - timedelta(hours=5 - idx)
        end = start + timedelta(hours=1)
        base = 100.0 + idx
        candles.append(
            CanonicalCandle(
                symbol="BTCUSDT",
                provider="binance",
                timeframe="1h",
                interval_start=start,
                interval_end=end,
                open=base,
                high=base + 2.0,
                low=base - 1.0,
                close=base + 1.0,
                volume=150.0 + idx * 10.0,
                price_unit="USDT",
                volume_unit="BTC",
                is_closed=True,
                source_timestamp=end,
                received_at=end + timedelta(seconds=1),
            )
        )
    return MarketContextEncoder(lookback=5).encode(candles)


class _FakeForecaster(GeminiForecaster):
    def __init__(self, handler):
        super().__init__(
            function_url="https://example.vercel.app/api/forecast/step",
            service_token="test-token",
            enabled=True,
            model="gemini-3.8-flash",
            transport=httpx.MockTransport(lambda req: httpx.Response(200)),
        )
        self._handler = handler
        self.calls: list[dict] = []

    async def predict_one_step(
        self,
        *,
        context,
        step_index: int,
        horizon: int,
        target_timestamp: datetime,
        prior_predicted_steps=None,
        model=None,
    ) -> GeminiStepResult:
        self.calls.append(
            {
                "step_index": step_index,
                "horizon": horizon,
                "target_timestamp": target_timestamp,
                "prior_predicted_steps": list(prior_predicted_steps or []),
            }
        )
        return self._handler(step_index, prior_predicted_steps or [])


def _step_result(step_index: int, *, high_offset: float = 2.0, tokens: int = 100) -> GeminiStepResult:
    base = 105.0 + step_index
    return GeminiStepResult(
        candidate=ForecastStepCandidate(
            step=step_index,
            open=base,
            high=base + high_offset,
            low=base - 1.0,
            close=base + 1.0,
            volume=180.0,
            scenario_note=f"step-{step_index}",
        ),
        model="gemini-3.8-flash",
        prompt_version=PROMPT_VERSION,
        schema_version=RESPONSE_SCHEMA_VERSION,
        latency_ms=42,
        request_id=f"req-{step_index}",
        usage=ForecastUsage(
            prompt_tokens=tokens // 2,
            output_tokens=tokens // 2,
            thinking_tokens=0,
            total_tokens=tokens,
        ),
    )


class SequentialRunnerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.schema = "test_" + uuid.uuid4().hex
        self.schema_patch = patch.dict(os.environ, {"DATABASE_SCHEMA": self.schema})
        self.schema_patch.start()
        self.repo = ForecastJobRepository()
        self.repo.ensure_schema()
        self.context = _sample_context()

    def tearDown(self):
        self.schema_patch.stop()
        with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
            conn.execute('DROP SCHEMA IF EXISTS "' + self.schema + '" CASCADE')

    async def test_runs_h_sequential_steps_and_accumulates_prior_predictions(self):
        forecaster = _FakeForecaster(lambda step, _prior: _step_result(step))
        runner = SequentialForecastRunner(repository=self.repo, forecaster=forecaster)

        job, created = runner.create_job(
            owner_id="owner-1",
            idempotency_key="idem-h3",
            context=self.context,
            horizon=3,
        )
        self.assertTrue(created)
        self.assertEqual(job.status, "QUEUED")

        finished = await runner.run_job(job.id, worker_id="worker-a")
        self.assertEqual(finished.status, "SUCCEEDED")
        self.assertEqual(finished.completed_steps, 3)
        self.assertEqual(finished.total_tokens, 300)
        self.assertEqual(len(forecaster.calls), 3)
        self.assertEqual(len(forecaster.calls[0]["prior_predicted_steps"]), 0)
        self.assertEqual([s["step"] for s in forecaster.calls[1]["prior_predicted_steps"]], [1])
        self.assertEqual([s["step"] for s in forecaster.calls[2]["prior_predicted_steps"]], [1, 2])

        steps = self.repo.list_steps(job.id)
        self.assertEqual([s.step_index for s in steps], [1, 2, 3])

    async def test_invalid_candidate_stops_without_entering_next_context_or_db(self):
        def handler(step, _prior):
            if step == 2:
                # high < close violates OHLC invariants in ForecastStepValidator
                return _step_result(step, high_offset=0.2)
            return _step_result(step)

        forecaster = _FakeForecaster(handler)
        runner = SequentialForecastRunner(repository=self.repo, forecaster=forecaster)
        job, _ = runner.create_job(
            owner_id="owner-1",
            idempotency_key="idem-invalid",
            context=self.context,
            horizon=3,
        )

        finished = await runner.run_job(job.id, worker_id="worker-a")
        self.assertEqual(finished.status, "PARTIAL")
        self.assertEqual(finished.completed_steps, 1)
        self.assertEqual(finished.error_code, "INVALID_CANDLE_INVARIANTS")
        self.assertEqual([s.step_index for s in self.repo.list_steps(job.id)], [1])

    async def test_idempotent_create_and_duplicate_step_protection(self):
        forecaster = _FakeForecaster(lambda step, _prior: _step_result(step))
        runner = SequentialForecastRunner(repository=self.repo, forecaster=forecaster)

        job1, created1 = runner.create_job(
            owner_id="owner-1",
            idempotency_key="idem-same",
            context=self.context,
            horizon=2,
        )
        job2, created2 = runner.create_job(
            owner_id="owner-1",
            idempotency_key="idem-same",
            context=self.context,
            horizon=2,
        )
        self.assertTrue(created1)
        self.assertFalse(created2)
        self.assertEqual(job1.id, job2.id)

        await runner.run_job(job1.id, worker_id="worker-a")
        # Attempting to insert duplicate step_index=1 must raise an integrity error.
        steps = self.repo.list_steps(job1.id)
        with self.assertRaises(Exception):
            with self.repo._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO llm_forecast_steps (
                      job_id, step_index, target_timestamp, open, high, low, close,
                      model_alias, model_version, prompt_version, schema_version,
                      validation_status, latency_ms, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        job1.id,
                        1,
                        steps[0].target_timestamp,
                        100.0,
                        101.0,
                        99.0,
                        100.5,
                        "gemini-flash",
                        "gemini-3.8-flash",
                        PROMPT_VERSION,
                        RESPONSE_SCHEMA_VERSION,
                        "VALID",
                        10,
                        steps[0].created_at,
                    ),
                )

    async def test_bounded_retries_and_retry_exhaustion(self):
        attempts = {"count": 0}

        def handler(step, _prior):
            attempts["count"] += 1
            if step == 1 and attempts["count"] == 1:
                raise ForecastProviderError("GEMINI_RATE_LIMITED", retryable=True)
            if step == 2:
                raise ForecastProviderError("FORECAST_FUNCTION_TIMEOUT", retryable=True)
            return _step_result(step)

        forecaster = _FakeForecaster(handler)
        limits = ForecastLimits(max_retries_per_step=1, max_horizon=6)
        runner = SequentialForecastRunner(repository=self.repo, forecaster=forecaster, limits=limits)
        job, _ = runner.create_job(
            owner_id="owner-1",
            idempotency_key="idem-retry",
            context=self.context,
            horizon=2,
        )

        finished = await runner.run_job(job.id, worker_id="worker-a")
        self.assertEqual(finished.status, "PARTIAL")
        self.assertEqual(finished.completed_steps, 1)
        self.assertEqual(finished.retry_count, 2)
        self.assertEqual(finished.error_code, "FORECAST_FUNCTION_TIMEOUT")

    async def test_cancellation_queued_and_mid_run(self):
        forecaster = _FakeForecaster(lambda step, _prior: _step_result(step))
        runner = SequentialForecastRunner(repository=self.repo, forecaster=forecaster)

        queued_job, _ = runner.create_job(
            owner_id="owner-1",
            idempotency_key="idem-cancel-q",
            context=self.context,
            horizon=2,
        )
        cancelled = runner.cancel_job(queued_job.id, owner_id="owner-1")
        self.assertIsNotNone(cancelled)
        self.assertEqual(cancelled.status, "CANCELLED")

        def cancel_after_step_1(step, _prior):
            if step == 1:
                runner.cancel_job(running_job.id, owner_id="owner-1")
            return _step_result(step)

        forecaster2 = _FakeForecaster(cancel_after_step_1)
        runner2 = SequentialForecastRunner(repository=self.repo, forecaster=forecaster2)
        running_job, _ = runner2.create_job(
            owner_id="owner-1",
            idempotency_key="idem-cancel-r",
            context=self.context,
            horizon=3,
        )
        finished = await runner2.run_job(running_job.id, worker_id="worker-a")
        self.assertEqual(finished.status, "PARTIAL")
        self.assertEqual(finished.completed_steps, 1)
        self.assertEqual(finished.terminal_reason, "USER_CANCELLED")

    async def test_lease_recovery_and_concurrent_worker_exclusion(self):
        clock = {"now": datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)}
        forecaster = _FakeForecaster(lambda step, _prior: _step_result(step))
        limits = ForecastLimits(lease_seconds=30, job_ttl_seconds=300)
        runner = SequentialForecastRunner(
            repository=self.repo,
            forecaster=forecaster,
            limits=limits,
            now_fn=lambda: clock["now"],
        )
        job, _ = runner.create_job(
            owner_id="owner-1",
            idempotency_key="idem-lease",
            context=self.context,
            horizon=2,
        )
        claimed = self.repo.claim_job(job.id, worker_id="worker-1", lease_seconds=30, now=clock["now"])
        self.assertIsNotNone(claimed)
        # Concurrent worker cannot claim while lease is active.
        blocked = self.repo.claim_job(job.id, worker_id="worker-2", lease_seconds=30, now=clock["now"])
        self.assertIsNone(blocked)

        # Advance past lease expiry; worker-2 can now recover and complete the job.
        clock["now"] = clock["now"] + timedelta(seconds=45)
        reclaimable = runner.recover_stale_jobs()
        self.assertEqual([j.id for j in reclaimable], [job.id])

        finished = await runner.run_job(job.id, worker_id="worker-2")
        self.assertEqual(finished.status, "SUCCEEDED")
        self.assertEqual(finished.completed_steps, 2)

    async def test_stale_worker_cannot_finalize_job_after_lease_reclaim(self):
        clock = {"now": datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)}
        runner = SequentialForecastRunner(
            repository=self.repo,
            forecaster=_FakeForecaster(lambda step, _prior: _step_result(step)),
            limits=ForecastLimits(lease_seconds=30, job_ttl_seconds=300),
            now_fn=lambda: clock["now"],
        )
        job, _ = runner.create_job(
            owner_id="owner-1",
            idempotency_key="idem-stale-finalizer",
            context=self.context,
            horizon=2,
        )
        self.assertIsNotNone(self.repo.claim_job(
            job.id, worker_id="worker-old", lease_seconds=30, now=clock["now"]
        ))
        clock["now"] += timedelta(seconds=45)
        self.assertIsNotNone(self.repo.claim_job(
            job.id, worker_id="worker-new", lease_seconds=30, now=clock["now"]
        ))
        with self.assertRaises(RuntimeError):
            self.repo.finalize_job(
                job.id, status="FAILED", expected_worker_id="worker-old", now=clock["now"]
            )
        current = self.repo.get_job(job.id)
        self.assertEqual(current.status, "RUNNING")
        self.assertEqual(current.lease_owner, "worker-new")

    async def test_cancel_race_before_provider_call_finishes_as_cancelled(self):
        runner = SequentialForecastRunner(
            repository=self.repo,
            forecaster=_FakeForecaster(lambda step, _prior: _step_result(step)),
        )
        job, _ = runner.create_job(
            owner_id="owner-1",
            idempotency_key="idem-cancel-race",
            context=self.context,
            horizon=2,
        )
        original = runner._execute_step_with_retries
        async def cancel_before_call(**kwargs):
            runner.cancel_job(job.id, owner_id="owner-1")
            return None, "USER_CANCELLED"
        runner._execute_step_with_retries = cancel_before_call
        finished = await runner.run_job(job.id, worker_id="worker-cancel")
        self.assertEqual(finished.status, "CANCELLED")
        self.assertEqual(finished.terminal_reason, "USER_CANCELLED")
        runner._execute_step_with_retries = original

    async def test_server_limits_enforced(self):
        forecaster = _FakeForecaster(lambda step, _prior: _step_result(step, tokens=600))
        limits = ForecastLimits(
            max_horizon=3,
            max_concurrent_jobs=1,
            max_tokens_per_job=1000,
        )
        runner = SequentialForecastRunner(repository=self.repo, forecaster=forecaster, limits=limits)

        with self.assertRaises(ForecastJobLimitError) as ctx:
            runner.create_job(
                owner_id="owner-1",
                idempotency_key="idem-h-too-big",
                context=self.context,
                horizon=4,
            )
        self.assertEqual(ctx.exception.code, "HORIZON_LIMIT_EXCEEDED")

        job1, _ = runner.create_job(
            owner_id="owner-1",
            idempotency_key="idem-c1",
            context=self.context,
            horizon=3,
        )
        with self.assertRaises(ForecastJobLimitError) as ctx2:
            runner.create_job(
                owner_id="owner-1",
                idempotency_key="idem-c2",
                context=self.context,
                horizon=2,
            )
        self.assertEqual(ctx2.exception.code, "CONCURRENCY_LIMIT_EXCEEDED")

        finished = await runner.run_job(job1.id, worker_id="worker-a")
        # Step 1 (600) + Step 2 (600) = 1200 >= 1000 token ceiling -> stops before step 3.
        self.assertEqual(finished.status, "PARTIAL")
        self.assertEqual(finished.completed_steps, 2)
        self.assertEqual(finished.error_code, "JOB_TOKEN_BUDGET_EXCEEDED")
