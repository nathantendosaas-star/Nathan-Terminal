"""Tests for M5 authenticated LLM forecast jobs REST API."""
from __future__ import annotations

import os
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import psycopg
from fastapi.testclient import TestClient

from app.main import app
from app.forecasting.jobs_router import _BACKGROUND_TASKS, _fetch_candles, _schedule_runner


def _raw_candles(count: int = 40):
    origin = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)
    items = []
    for idx in range(count):
        start = origin - timedelta(hours=count - idx)
        end = start + timedelta(hours=1)
        base = 100.0 + idx * 0.5
        items.append(
            {
                "time": start.isoformat(),
                "close_time": end.isoformat(),
                "open": base,
                "high": base + 1.5,
                "low": base - 1.0,
                "close": base + 0.5,
                "volume": 200.0 + idx,
            }
        )
    return items


class LlmForecastJobsApiTests(unittest.TestCase):
    def setUp(self):
        self.schema = "test_" + uuid.uuid4().hex
        self.schema_patch = patch.dict(
            os.environ,
            {
                "DATABASE_SCHEMA": self.schema,
                "FORECAST_GEMINI_ENABLED": "false",
            },
        )
        self.schema_patch.start()
        self.client = TestClient(app)

    def tearDown(self):
        self.client.close()
        self.schema_patch.stop()
        with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
            conn.execute('DROP SCHEMA IF EXISTS "' + self.schema + '" CASCADE')

    def test_background_scheduler_creates_task_on_event_loop(self):
        async def exercise():
            runner = type("Runner", (), {})()
            runner.run_job = AsyncMock(return_value=None)
            before = set(_BACKGROUND_TASKS)
            await _schedule_runner(runner, "job-schedule-test")
            created_tasks = _BACKGROUND_TASKS - before
            self.assertEqual(len(created_tasks), 1)
            await asyncio.gather(*created_tasks)
            runner.run_job.assert_awaited_once_with("job-schedule-test")

        import asyncio
        asyncio.run(exercise())

    def test_fetch_candles_accepts_provider_adapter_list_return(self):
        async def exercise():
            with patch(
                "app.forecasting.jobs_router.get_binance_candles",
                new=AsyncMock(return_value=_raw_candles()),
            ) as provider_call:
                candles = await _fetch_candles("BTCUSDT", "binance", "1h", 42)
                provider_call.assert_awaited_once_with("BTCUSDT", interval="1h", limit=42)
                self.assertEqual(candles, _raw_candles())

        import asyncio
        asyncio.run(exercise())

    def test_status_defaults_to_disabled_and_exposes_no_secrets(self):
        res = self.client.get("/api/v1/forecasts/llm/status")
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertFalse(body["enabled"])
        self.assertTrue(body["experimental"])
        self.assertIn("BTCUSDT", body["allowed_symbols"])
        self.assertNotIn("service_token", body)
        self.assertNotIn("api_key", body)

    def test_create_job_rejected_when_feature_disabled(self):
        res = self.client.post(
            "/api/v1/forecasts/llm/jobs",
            json={
                "symbol": "BTCUSDT",
                "provider": "binance",
                "timeframe": "1h",
                "horizon": 3,
                "lookback": 32,
                "idempotency_key": "idem-disabled-1234",
            },
        )
        self.assertEqual(res.status_code, 503)

    def test_create_job_rejects_client_supplied_model_or_prompt_fields(self):
        with patch.dict(os.environ, {"FORECAST_GEMINI_ENABLED": "true"}):
            res = self.client.post(
                "/api/v1/forecasts/llm/jobs",
                json={
                    "symbol": "BTCUSDT",
                    "provider": "binance",
                    "timeframe": "1h",
                    "horizon": 3,
                    "lookback": 32,
                    "idempotency_key": "idem-extra-field-1234",
                    "model": "gemini-pro",
                },
            )
            self.assertEqual(res.status_code, 422)

    def test_create_job_rejects_symbol_provider_mismatch(self):
        with (
            patch.dict(os.environ, {"FORECAST_GEMINI_ENABLED": "true"}),
            patch("app.forecasting.jobs_router._fetch_candles", new=AsyncMock()) as fetch_candles,
        ):
            res = self.client.post(
                "/api/v1/forecasts/llm/jobs",
                json={
                    "symbol": "AAPL",
                    "provider": "binance",
                    "timeframe": "1h",
                    "horizon": 3,
                    "lookback": 32,
                    "idempotency_key": "idem-invalid-provider-1234",
                },
                headers={"Authorization": "Bearer owner-a-token"},
            )
            self.assertEqual(res.status_code, 422)
            fetch_candles.assert_not_awaited()

    def test_owner_isolation_idempotency_and_cancel_flow(self):
        with (
            patch.dict(os.environ, {"FORECAST_GEMINI_ENABLED": "true"}),
            patch("app.forecasting.jobs_router._fetch_candles", new=AsyncMock(return_value=_raw_candles())),
            patch("app.forecasting.jobs_router._schedule_runner"),
        ):
            headers_a = {"Authorization": "Bearer owner-a-token"}
            headers_b = {"Authorization": "Bearer owner-b-token"}
            payload = {
                "symbol": "BTCUSDT",
                "provider": "binance",
                "timeframe": "1h",
                "horizon": 3,
                "lookback": 32,
                "idempotency_key": "idem-owner-flow-1234",
            }
            created_res = self.client.post("/api/v1/forecasts/llm/jobs", json=payload, headers=headers_a)
            self.assertEqual(created_res.status_code, 200)
            self.assertTrue(created_res.json()["created"])
            job_id = created_res.json()["job"]["job_id"]

            # Idempotent retry returns the same job without creating a duplicate.
            dup_res = self.client.post("/api/v1/forecasts/llm/jobs", json=payload, headers=headers_a)
            self.assertEqual(dup_res.status_code, 200)
            self.assertFalse(dup_res.json()["created"])
            self.assertEqual(dup_res.json()["job"]["job_id"], job_id)

            # Owner B cannot read or cancel Owner A's job.
            self.assertEqual(self.client.get(f"/api/v1/forecasts/llm/jobs/{job_id}", headers=headers_b).status_code, 404)
            self.assertEqual(self.client.get(f"/api/v1/forecasts/llm/jobs/{job_id}/result", headers=headers_b).status_code, 404)
            self.assertEqual(self.client.post(f"/api/v1/forecasts/llm/jobs/{job_id}/cancel", headers=headers_b).status_code, 404)

            # Owner A can recover latest job and cancel it.
            latest_res = self.client.get("/api/v1/forecasts/llm/jobs/latest", headers=headers_a)
            self.assertEqual(latest_res.status_code, 200)
            self.assertEqual(latest_res.json()["job"]["job_id"], job_id)

            cancel_res = self.client.post(f"/api/v1/forecasts/llm/jobs/{job_id}/cancel", headers=headers_a)
            self.assertEqual(cancel_res.status_code, 200)
            self.assertEqual(cancel_res.json()["job"]["status"], "CANCELLED")
