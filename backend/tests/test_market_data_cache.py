import unittest
from datetime import datetime, timedelta, timezone
from app.market_data.cache import cache_is_fresh, merge_candles, prefetch_limit, refresh_fetch_limit

def candle(stamp, close=1.0):
    return {"time": stamp.isoformat(), "close_time": (stamp + timedelta(minutes=1)).isoformat(), "open": close, "high": close, "low": close, "close": close, "volume": 1.0}

class MarketCandleCacheTests(unittest.TestCase):
    def test_prefetches_seven_days_for_supported_timeframes(self):
        self.assertEqual(prefetch_limit("1h", 100), 168)
        self.assertEqual(prefetch_limit("15m", 100), 672)

    def test_prefetch_is_bounded_for_one_minute(self):
        self.assertEqual(prefetch_limit("1m", 100, "binance"), 10080)
        self.assertEqual(prefetch_limit("1m", 100, "twelvedata"), 5000)

    def test_cached_refresh_fetches_only_latest_bars(self):
        now = datetime(2026, 11, 30, 12, tzinfo=timezone.utc)
        cached = [candle(now - timedelta(minutes=1))]
        self.assertEqual(refresh_fetch_limit("1m", 1, "binance", cached, now=now), 4)
        self.assertEqual(refresh_fetch_limit("1m", 1, "binance", [candle(now - timedelta(hours=8))], now=now), 483)
        self.assertEqual(refresh_fetch_limit("1h", 500, "binance", cached, now=now), 500)

    def test_merge_deduplicates_and_keeps_rolling_seven_days(self):
        now = datetime(2026, 11, 30, tzinfo=timezone.utc)
        old = candle(now - timedelta(days=8))
        recent = candle(now - timedelta(hours=1), 10)
        replacement = candle(now - timedelta(hours=1), 11)
        merged = merge_candles([old, recent], [replacement], now=now)
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]["close"], 11)

    def test_weekly_and_monthly_cache_keep_timeframe_relevant_history(self):
        now = datetime(2026, 11, 30, tzinfo=timezone.utc)
        weekly = candle(now - timedelta(days=30))
        monthly = candle(now - timedelta(days=60))
        self.assertEqual(len(merge_candles([], [weekly], interval="1w", now=now)), 1)
        self.assertEqual(len(merge_candles([], [monthly], interval="1M", now=now)), 1)

    def test_cache_freshness(self):
        now = datetime(2026, 11, 30, tzinfo=timezone.utc)
        self.assertTrue(cache_is_fresh(now - timedelta(seconds=30), now=now))
        self.assertFalse(cache_is_fresh(now - timedelta(minutes=2), now=now))
        self.assertFalse(cache_is_fresh(None, now=now))

if __name__ == "__main__":
    unittest.main()