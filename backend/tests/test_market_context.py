from datetime import datetime, timedelta, timezone
import unittest

from app.forecasting.market_context import MarketContextEncoder

BASE = datetime(2026, 1, 1, tzinfo=timezone.utc)


def candles(count=60, *, missing_volume=False):
    result = []
    for index in range(count):
        start = BASE + timedelta(hours=index)
        close = 100 + index * 0.5
        result.append({
            "symbol": "BTCUSDT", "provider": "binance_spot", "timeframe": "1h",
            "interval_start": start, "interval_end": start + timedelta(hours=1),
            "open": close - 0.2, "high": close + 1.0, "low": close - 1.0,
            "close": close, "volume": None if missing_volume else 10 + index,
            "amount": None, "price_unit": "USDT", "volume_unit": "BTC",
            "is_closed": True, "source_timestamp": start + timedelta(hours=1),
            "received_at": start + timedelta(hours=1, minutes=1),
            "quality_flags": [],
        })
    return result


class MarketContextEncoderTests(unittest.TestCase):
    def test_same_snapshot_and_feature_version_produce_same_context_and_hash(self):
        source = candles()
        encoder = MarketContextEncoder(lookback=60)
        first = encoder.encode(source)
        second = encoder.encode(source)
        self.assertEqual(first.model_dump(mode="json"), second.model_dump(mode="json"))
        self.assertEqual(first.snapshot_hash, second.snapshot_hash)

    def test_context_contains_provenance_versions_and_canonical_timestamps(self):
        context = MarketContextEncoder().encode(candles())
        self.assertEqual(context.schema_version, "market-context.v1")
        self.assertEqual(context.feature_version, "ohlcv-features.v1")
        self.assertEqual(context.symbol, "BTCUSDT")
        self.assertEqual(context.provider, "BINANCE_SPOT")
        self.assertEqual(context.timeframe, "1h")
        self.assertTrue(context.last_closed_candle_at.endswith("+00:00"))
        self.assertEqual(len(context.snapshot_hash), 64)
        self.assertEqual(context.freshness["status"], "unassessed")
        self.assertEqual(context.freshness["age_seconds_at_receive"], 60.0)

    def test_feature_calculations_are_documented_and_price_relative(self):
        context = MarketContextEncoder(lookback=60).encode(candles())
        first = context.candles[0]
        last = context.candles[-1]
        self.assertIsNone(first["return_pct"])
        self.assertAlmostEqual(last["return_pct"], (0.5 / 129.0) * 100, places=8)
        self.assertIsNotNone(last["momentum_5_pct"])
        self.assertIsNotNone(last["distance_sma_50_pct"])
        self.assertGreater(last["range_pct"], 0)
        self.assertGreaterEqual(last["upper_wick_pct_of_range"], 0)
        self.assertGreaterEqual(last["lower_wick_pct_of_range"], 0)

    def test_volume_missing_remains_null_not_zero(self):
        context = MarketContextEncoder().encode(candles(3, missing_volume=True))
        self.assertTrue(all(row["volume"] is None for row in context.candles))
        self.assertEqual(context.data_quality["volume_available_count"], 0)
        self.assertTrue(all(row["relative_volume_20"] is None for row in context.candles))

    def test_lookback_is_bounded_and_recent_intervals_are_kept(self):
        context = MarketContextEncoder(lookback=10).encode(candles(30))
        self.assertEqual(len(context.candles), 10)
        self.assertEqual(context.candles[0]["interval_start"], (BASE + timedelta(hours=20)).isoformat())
        self.assertEqual(context.candles[-1]["interval_start"], (BASE + timedelta(hours=29)).isoformat())

    def test_context_size_limit_fails_closed(self):
        with self.assertRaisesRegex(ValueError, "exceeding"):
            MarketContextEncoder(lookback=128, max_payload_bytes=1024).encode(candles(128))

    def test_no_future_values_are_used_by_features_at_each_origin(self):
        original = candles(60)
        baseline = MarketContextEncoder(lookback=60).encode(original)
        changed_future = [dict(item) for item in original]
        changed_future[-1]["close"] += 1000
        changed_future[-1]["high"] += 1000
        changed_future[-1]["open"] += 1000
        changed = MarketContextEncoder(lookback=60).encode(changed_future)
        self.assertEqual(baseline.candles[30], changed.candles[30])

    def test_configured_staleness_limit_rejects_old_snapshot(self):
        with self.assertRaisesRegex(ValueError, "stale"):
            MarketContextEncoder(max_staleness_seconds=30).encode(candles(3))


if __name__ == "__main__":
    unittest.main()
