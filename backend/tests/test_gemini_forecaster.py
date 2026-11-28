import json
import unittest
from datetime import datetime, timezone

import httpx

from app.forecasting.gemini_forecaster import (
    ForecastProviderError,
    GeminiForecaster,
    PROMPT_VERSION,
    RESPONSE_SCHEMA_VERSION,
)


class GeminiForecasterTests(unittest.IsolatedAsyncioTestCase):
    def make_forecaster(self, handler, **overrides):
        transport = httpx.MockTransport(handler)
        return GeminiForecaster(
            function_url="https://nathan-terminal.vercel.app/api/forecast/step",
            service_token="test-service-token",
            enabled=True,
            model="gemini-3.8-flash",
            timeout_seconds=5,
            transport=transport,
            **overrides,
        )

    def context(self):
        return {
            "schema_version": "market-context.v1",
            "feature_version": "ohlcv-features.v1",
            "symbol": "BTCUSDT",
            "provider": "BINANCE_SPOT",
            "timeframe": "1h",
            "price_unit": "USDT",
            "volume_unit": "BTC",
            "observed_from": "2026-01-01T00:00:00+00:00",
            "observed_to": "2026-01-01T02:00:00+00:00",
            "snapshot_created_at": "2026-01-01T02:00:01+00:00",
            "last_closed_candle_at": "2026-01-01T02:00:00+00:00",
            "candles": [{"open": 100, "high": 102, "low": 99, "close": 101}],
            "data_quality": {"candle_count": 1},
            "freshness": {"status": "fresh"},
            "missing_intervals": [],
            "snapshot_hash": "a" * 64,
            "serialized_bytes": 100,
        }

    def success_payload(self):
        return {
            "response_text": json.dumps({
                "step": 1, "open": 101.0, "high": 103.0, "low": 100.0,
                "close": 102.0, "volume": None, "scenario_note": None,
            }),
            "model": "gemini-3.8-flash",
            "latency_ms": 420,
            "request_id": "gemini-request-1",
            "usage": {
                "prompt_tokens": 900,
                "output_tokens": 60,
                "thinking_tokens": 12,
                "total_tokens": 972,
            },
        }

    async def test_single_step_request_decodes_candidate_and_usage(self):
        def handler(request):
            self.assertEqual(request.headers["Authorization"], "Bearer test-service-token")
            body = json.loads(request.content)
            self.assertEqual(body["step"], 1)
            self.assertEqual(body["horizon"], 2)
            self.assertEqual(body["model"], "gemini-3.8-flash")
            self.assertEqual(body["prior_predicted_steps"], [])
            return httpx.Response(200, json=self.success_payload())

        forecaster = self.make_forecaster(handler)
        result = await forecaster.predict_one_step(
            context=self.context(),
            step_index=1,
            horizon=2,
            target_timestamp=datetime(2026, 1, 1, 3, tzinfo=timezone.utc),
        )
        self.assertEqual(result.candidate.step, 1)
        self.assertEqual(result.candidate.close, 102.0)
        self.assertEqual(result.model, "gemini-3.8-flash")
        self.assertEqual(result.prompt_version, PROMPT_VERSION)
        self.assertEqual(result.schema_version, RESPONSE_SCHEMA_VERSION)
        self.assertEqual(result.usage.total_tokens, 972)
        self.assertEqual(result.latency_ms, 420)

    async def test_supports_the_second_allowlisted_model(self):
        def handler(request):
            body = json.loads(request.content)
            self.assertEqual(body["model"], "gemini-3.6-flash")
            payload = self.success_payload()
            payload["model"] = "gemini-3.6-flash"
            return httpx.Response(200, json=payload)

        forecaster = self.make_forecaster(handler)
        result = await forecaster.predict_one_step(
            context=self.context(),
            step_index=1,
            horizon=1,
            target_timestamp=datetime(2026, 1, 1, 3, tzinfo=timezone.utc),
            model="gemini-3.6-flash",
        )
        self.assertEqual(result.model, "gemini-3.6-flash")

    async def test_disabled_provider_fails_closed(self):
        forecaster = GeminiForecaster(enabled=False)
        with self.assertRaisesRegex(ForecastProviderError, "FORECAST_DISABLED"):
            await forecaster.predict_one_step(
                context=self.context(), step_index=1, horizon=1,
                target_timestamp=datetime(2026, 1, 1, 3, tzinfo=timezone.utc),
            )

    async def test_rate_limit_is_retryable(self):
        def handler(request):
            return httpx.Response(429, json={"error": "GEMINI_RATE_LIMITED"})

        forecaster = self.make_forecaster(handler)
        with self.assertRaises(ForecastProviderError) as raised:
            await forecaster.predict_one_step(
                context=self.context(), step_index=1, horizon=1,
                target_timestamp=datetime(2026, 1, 1, 3, tzinfo=timezone.utc),
            )
        self.assertEqual(raised.exception.code, "GEMINI_RATE_LIMITED")
        self.assertTrue(raised.exception.retryable)

    async def test_invalid_model_candidate_is_rejected(self):
        def handler(request):
            payload = self.success_payload()
            payload["response_text"] = '{"step":1,"open":"101","high":103,"low":100,"close":102}'
            return httpx.Response(200, json=payload)

        forecaster = self.make_forecaster(handler)
        with self.assertRaisesRegex(ForecastProviderError, "GEMINI_INVALID_CANDIDATE"):
            await forecaster.predict_one_step(
                context=self.context(), step_index=1, horizon=1,
                target_timestamp=datetime(2026, 1, 1, 3, tzinfo=timezone.utc),
            )

    async def test_wrong_step_is_rejected(self):
        def handler(request):
            payload = self.success_payload()
            payload["response_text"] = payload["response_text"].replace('"step": 1', '"step": 2')
            return httpx.Response(200, json=payload)

        forecaster = self.make_forecaster(handler)
        with self.assertRaisesRegex(ForecastProviderError, "GEMINI_STEP_MISMATCH"):
            await forecaster.predict_one_step(
                context=self.context(), step_index=1, horizon=1,
                target_timestamp=datetime(2026, 1, 1, 3, tzinfo=timezone.utc),
            )

    async def test_invalid_prior_chain_is_rejected_before_network_call(self):
        def handler(request):
            self.fail("The Vercel function must not be called for an invalid prior chain.")

        forecaster = self.make_forecaster(handler)
        with self.assertRaisesRegex(ForecastProviderError, "INVALID_PRIOR_STEPS"):
            await forecaster.predict_one_step(
                context=self.context(), step_index=2, horizon=2,
                target_timestamp=datetime(2026, 1, 1, 4, tzinfo=timezone.utc),
                prior_predicted_steps=[],
            )


if __name__ == "__main__":
    unittest.main()
