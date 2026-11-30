import asyncio
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from fastapi import HTTPException

from app.analysis.chat_router import ChatMessage, DEFAULT_MARKET_CHAT_MODEL, GEMINI_GENERATION_CONFIG, GEMINI_MODELS as CHAT_GEMINI_MODELS, MarketChatRequest, _fallback_market_answer, _fetch_binance_safely, _fetch_twelve_data_safely, _fetch_market_series, _market_context, _normalize_symbol, _system_instruction, _twelve_data_symbol


class TwelveDataFallbackTests(unittest.IsolatedAsyncioTestCase):
    async def test_timeout_is_returned_as_unavailable_context_not_raised(self):
        with patch("app.analysis.chat_router.get_twelve_data_candles", side_effect=asyncio.TimeoutError):
            candles, warning = await _fetch_twelve_data_safely("AAPL", "1h", 72)
        self.assertEqual(candles, [])
        self.assertIn("timed out", warning)

    async def test_market_context_survives_when_both_twelve_data_calls_fail(self):
        with patch("app.analysis.chat_router.get_twelve_data_candles", side_effect=HTTPException(status_code=504, detail="timeout")), patch("app.analysis.chat_router.get_binance_candles", side_effect=HTTPException(status_code=503, detail="unavailable")), patch("app.analysis.chat_router.read_cache", return_value=([], None)), patch("app.analysis.chat_router._fetch_yahoo_daily", return_value=([], "Yahoo unavailable")):
            context = await _market_context("AAPL", "twelvedata", "1h")
        self.assertFalse(context["market_data_available"])
        self.assertIsNone(context["latest_available_price"])
        self.assertGreaterEqual(len(context["market_data_warnings"]), 2)
        self.assertTrue(any("Yahoo unavailable" in warning for warning in context["market_data_warnings"]))

    async def test_daily_candles_are_used_when_intraday_times_out(self):
        async def fake_candles(symbol, interval="1h", limit=100):
            if interval == "1h":
                raise HTTPException(status_code=504, detail="timeout")
            return [
                {"time": "2026-11-27T00:00:00+00:00", "open": 100.0, "high": 102.0, "low": 99.0, "close": 101.0, "volume": 1000.0},
                {"time": "2026-11-28T00:00:00+00:00", "open": 101.0, "high": 104.0, "low": 100.0, "close": 103.0, "volume": 1200.0},
            ]
        with patch("app.analysis.chat_router.get_twelve_data_candles", side_effect=fake_candles), patch("app.analysis.chat_router.get_binance_candles", side_effect=HTTPException(status_code=503, detail="unavailable")), patch("app.analysis.chat_router.read_cache", return_value=([], None)):
            context = await _market_context("AAPL", "twelvedata", "1h")
        self.assertTrue(context["market_data_available"])
        self.assertEqual(context["latest_available_price"], 103.0)
        self.assertEqual(context["latest_price_interval_used"], "1d fallback")
        self.assertIsNone(context["technical_indicators"])

class BinanceFallbackTests(unittest.IsolatedAsyncioTestCase):
    async def test_binance_timeout_uses_cached_candles_instead_of_aborting_chat(self):
        cached = [{"time": "2026-11-30T10:00:00+00:00", "close_time": "2026-11-30T11:00:00+00:00", "open": 90000.0, "high": 91000.0, "low": 89000.0, "close": 90500.0, "volume": 10.0}]
        with patch("app.analysis.chat_router.get_binance_candles", side_effect=asyncio.TimeoutError), patch(
            "app.analysis.chat_router.read_cache", return_value=(cached, datetime.now(timezone.utc))
        ):
            candles, warning, stale = await _fetch_binance_safely("BTCUSDT", "1h", 72)
        self.assertEqual(candles, cached)
        self.assertIn("cached candles", warning)
        self.assertTrue(stale)

    async def test_binance_unavailable_without_cache_returns_empty_context(self):
        with patch("app.analysis.chat_router.get_binance_candles", side_effect=HTTPException(status_code=503, detail="unavailable")), patch(
            "app.analysis.chat_router.read_cache", return_value=([], None)
        ):
            candles, warning, stale = await _fetch_binance_safely("BTCUSDT", "1h", 72)
        self.assertEqual(candles, [])
        self.assertIn("HTTP 503", warning)
        self.assertFalse(stale)


class ProviderFailoverTests(unittest.IsolatedAsyncioTestCase):
    async def test_binance_preference_falls_back_to_twelve_data_for_same_symbol(self):
        candles = [{"time": "2026-11-30T10:00:00+00:00", "open": 100.0, "high": 102.0, "low": 99.0, "close": 101.0, "volume": 10.0}]
        with patch("app.analysis.chat_router._fetch_binance_safely", return_value=([], "Binance unavailable", False)), patch(
            "app.analysis.chat_router._fetch_twelve_data_safely", return_value=(candles, None)
        ):
            rows, source, stale, warnings = await _fetch_market_series("BTCUSDT", "1h", 72, "binance")
        self.assertEqual(rows, candles)
        self.assertEqual(source, "Twelve Data")
        self.assertFalse(stale)
        self.assertIn("Binance unavailable", warnings)

    async def test_twelve_data_preference_falls_back_to_binance_for_same_symbol(self):
        candles = [{"time": "2026-11-30T10:00:00+00:00", "open": 100.0, "high": 102.0, "low": 99.0, "close": 101.0, "volume": 10.0}]
        with patch("app.analysis.chat_router._fetch_twelve_data_safely", return_value=([], "Twelve Data unavailable")), patch(
            "app.analysis.chat_router._fetch_binance_safely", return_value=(candles, None, False)
        ):
            rows, source, stale, warnings = await _fetch_market_series("BTCUSDT", "1h", 72, "twelvedata")
        self.assertEqual(rows, candles)
        self.assertEqual(source, "Binance Spot")
        self.assertFalse(stale)
        self.assertIn("Twelve Data unavailable", warnings)

    async def test_crypto_symbols_are_converted_for_twelve_data(self):
        self.assertEqual(_twelve_data_symbol("BTCUSDT"), "BTC/USD")
        self.assertEqual(_twelve_data_symbol("ETHUSD"), "ETH/USD")
        self.assertEqual(_twelve_data_symbol("AAPL"), "AAPL")

    async def test_yahoo_daily_fallback_is_used_when_both_market_apis_fail(self):
        daily = [
            {"time": "2026-11-29T00:00:00+00:00", "open": 100.0, "high": 102.0, "low": 99.0, "close": 101.0, "volume": 1000.0},
            {"time": "2026-11-30T00:00:00+00:00", "open": 101.0, "high": 104.0, "low": 100.0, "close": 103.0, "volume": 1200.0},
        ]
        with patch("app.analysis.chat_router._fetch_market_series", return_value=([], "Unavailable", False, ["Providers down"])), patch(
            "app.analysis.chat_router._fetch_yahoo_daily", return_value=(daily, None)
        ):
            context = await _market_context("BTCUSDT", "binance", "1h")
        self.assertTrue(context["market_data_available"])
        self.assertEqual(context["latest_available_price"], 103.0)
        self.assertEqual(context["daily_provider"], "Yahoo Finance daily fallback")
        self.assertIn("daily OHLC data", " ".join(context["market_data_warnings"]))


class MarketChatTests(unittest.TestCase):
    def test_normalizes_provider_symbols(self):
        self.assertEqual(_normalize_symbol("btc/usdt", "binance"), "BTCUSDT")
        self.assertEqual(_normalize_symbol(" aapl ", "twelvedata"), "AAPL")

    def test_request_keeps_chat_history_bounded_by_schema(self):
        request = MarketChatRequest(
            symbol="BTCUSDT",
            provider="binance",
            interval="1h",
            message="What happened today?",
            history=[ChatMessage(role="user", content="Earlier question")],
        )
        self.assertEqual(request.history[0].role, "user")
        self.assertEqual(request.message, "What happened today?")

    def test_chat_model_defaults_to_flash_lite_and_allowlist_is_restricted(self):
        self.assertEqual(DEFAULT_MARKET_CHAT_MODEL, "gemini-3.5-flash-lite")
        self.assertEqual(CHAT_GEMINI_MODELS, ("gemini-3.6-flash", "gemini-3.5-flash-lite"))

    def test_gemini_generation_config_omits_unsupported_sampling_controls(self):
        self.assertEqual(GEMINI_GENERATION_CONFIG, {"maxOutputTokens": 1800})
        self.assertNotIn("temperature", GEMINI_GENERATION_CONFIG)

    def test_fallback_market_answer_uses_real_daily_candles_and_labels_gemini_outage(self):
        market = {
            "provider": "Binance Spot",
            "market_data_available": True,
            "latest_available_price": 60100.0,
            "data_as_of_utc": "2026-11-30T10:00:00+00:00",
            "recent_daily_ohlcv": [
                {"open": 59000.0, "high": 60500.0, "low": 58000.0, "close": 59500.0, "volume": 10.0},
                {"open": 59500.0, "high": 61000.0, "low": 59000.0, "close": 60100.0, "volume": 12.0},
            ],
            "market_data_warnings": [],
        }
        answer = _fallback_market_answer("BTCUSDT", market, {"items": []})
        self.assertIn("Gemini is temporarily unavailable", answer)
        self.assertIn("60,100.00 USD", answer)
        self.assertIn("up 1.01%", answer)
        self.assertIn("not a live tick quote", answer)

    def test_system_instruction_separates_chat_from_forecasting(self):
        instruction = _system_instruction()
        self.assertIn("NOT the chart-forecasting workflow", instruction)
        self.assertIn("latest candle close", instruction)
        self.assertIn("Never invent prices", instruction)
        self.assertIn("RSS", instruction)


if __name__ == "__main__":
    unittest.main()
