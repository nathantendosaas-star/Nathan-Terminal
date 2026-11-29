"""Tests for M7 controlled forecast enablement, kill switch, and monitoring."""
from __future__ import annotations

import os
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import psycopg
from fastapi.testclient import TestClient

from app.forecasting.market_context import MarketContextEncoder
from app.forecasting.market_data_validation import CanonicalCandle
from app.forecasting.repository import ForecastJobRepository
from app.forecasting.safeguards import compute_forecast_monitoring
from app.main import app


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


class ForecastSafeguardsTests(unittest.TestCase):
    def setUp(self):
        self.schema = "test_" + uuid.uuid4().hex
        self.schema_patch = patch.dict(
            os.environ,
            {
                "DATABASE_SCHEMA": self.schema,
                "FORECAST_GEMINI_ENABLED": "false",
                "FORECAST_GEMINI_KILL_SWITCH": "false",
            },
        )
        self.schema_patch.start()
        self.client = TestClient(app)

    def tearDown(self):
        self.client.close()
        self.schema_patch.stop()
        with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
            conn.execute('DROP SCHEMA IF EXISTS "' + self.schema + '" CASCADE')

    def test_kill_switch_disables_immediately_and_preserves_existing_jobs(self):
        with (
            patch.dict(os.environ, {"FORECAST_GEMINI_ENABLED": "true"}),
            patch("app.forecasting.jobs_router._fetch_candles", new=AsyncMock(return_value=_raw_candles())),
            patch("app.forecasting.jobs_router._schedule_runner"),
        ):
            created = self.client.post(
                "/api/v1/forecasts/llm/jobs",
                json={
                    "symbol": "BTCUSDT",
                    "provider": "binance",
                    "timeframe": "1h",
                    "horizon": 3,
                    "lookback": 32,
                    "idempotency_key": "idem-m7-before-kill-1234",
                },
            )
            self.assertEqual(created.status_code, 200)
            job_id = created.json()["job"]["job_id"]

            # Activate DB kill switch without redeploying.
            ks = self.client.post("/api/v1/forecasts/llm/kill-switch", json={"active": True})
            self.assertEqual(ks.status_code, 200)
            self.assertTrue(ks.json()["kill_switch_active"])
            self.assertFalse(ks.json()["enabled"])

            # New job creation is immediately blocked with 503.
            blocked = self.client.post(
                "/api/v1/forecasts/llm/jobs",
                json={
                    "symbol": "BTCUSDT",
                    "provider": "binance",
                    "timeframe": "1h",
                    "horizon": 3,
                    "lookback": 32,
                    "idempotency_key": "idem-m7-after-kill-1234",
                },
            )
            self.assertEqual(blocked.status_code, 503)

            # Existing job remains readable and uncorrupted after rollback/kill switch.
            existing = self.client.get(f"/api/v1/forecasts/llm/jobs/{job_id}")
            self.assertEqual(existing.status_code, 200)
            self.assertEqual(existing.json()["job"]["job_id"], job_id)

            monitoring = self.client.get("/api/v1/forecasts/llm/monitoring")
            self.assertEqual(monitoring.status_code, 200)
            body = monitoring.json()
            self.assertTrue(body["kill_switch_active"])
            self.assertIn("KILL_SWITCH_ACTIVE", body["alerts"])
            self.assertEqual(body["total_jobs"], 1)

    def test_monitoring_alerts_on_high_failure_rate(self):
        repo = ForecastJobRepository()
        repo.ensure_schema()
        origin = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)
        candles = [
            CanonicalCandle(
                symbol="BTCUSDT",
                provider="binance",
                timeframe="1h",
                interval_start=origin - timedelta(hours=5 - idx),
                interval_end=origin - timedelta(hours=4 - idx),
                open=100.0 + idx,
                high=102.0 + idx,
                low=99.0 + idx,
                close=101.0 + idx,
                volume=150.0,
                is_closed=True,
                source_timestamp=origin - timedelta(hours=4 - idx),
                received_at=origin - timedelta(hours=4 - idx),
            )
            for idx in range(5)
        ]
        context = MarketContextEncoder().encode(candles, lookback=5, now=origin + timedelta(seconds=5))
        for idx in range(5):
            job, _ = repo.create_or_get_job(
                owner_id="owner-1",
                idempotency_key=f"idem-fail-{idx}",
                context=context,
                horizon=2,
                model_alias="gemini-flash",
                model_version="gemini-3.8-flash",
                prompt_version="gemini-forecast-step.v1",
                response_schema_version="forecast-step.v1",
                ttl_seconds=300,
                now=origin,
            )
            repo.finalize_job(job.id, status="FAILED", error_code="TEST_FAIL", now=origin)

        summary = compute_forecast_monitoring(repo, now=origin)
        self.assertEqual(summary["total_jobs"], 5)
        self.assertEqual(summary["partial_or_failed_rate"], 1.0)
        self.assertIn("HIGH_FAILURE_RATE", summary["alerts"])


    def test_environment_kill_switch_cannot_be_cleared_by_database_endpoint(self):
        with patch.dict(
            os.environ,
            {"FORECAST_GEMINI_ENABLED": "true", "FORECAST_GEMINI_KILL_SWITCH": "true"},
        ):
            response = self.client.post(
                "/api/v1/forecasts/llm/kill-switch",
                json={"active": False},
            )
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.json()["kill_switch_active"])
            self.assertFalse(response.json()["enabled"])

            status = self.client.get("/api/v1/forecasts/llm/status")
            self.assertEqual(status.status_code, 200)
            self.assertTrue(status.json()["kill_switch_active"])
            self.assertFalse(status.json()["enabled"])
