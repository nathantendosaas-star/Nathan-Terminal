from datetime import datetime, timedelta, timezone
import unittest

from pydantic import ValidationError

from app.forecasting.market_data_validation import (
    CanonicalCandle,
    validate_candle_snapshot,
)

BASE = datetime(2026, 1, 1, tzinfo=timezone.utc)


def candle(index=0, **overrides):
    start = BASE + timedelta(hours=index)
    data = {
        "symbol": "BTCUSDT", "provider": "binance_spot", "timeframe": "1h",
        "interval_start": start, "interval_end": start + timedelta(hours=1),
        "open": 100.0, "high": 105.0, "low": 95.0, "close": 102.0,
        "volume": 10.0, "amount": None, "price_unit": "USDT",
        "volume_unit": "BTC", "is_closed": True,
        "source_timestamp": start + timedelta(hours=1),
        "received_at": start + timedelta(hours=1, minutes=1),
        "quality_flags": [],
    }
    data.update(overrides)
    return data


class MarketDataValidationTests(unittest.TestCase):
    def test_valid_candle_normalizes_utc_and_is_immutable(self):
        parsed = CanonicalCandle.model_validate(candle())
        self.assertEqual(parsed.symbol, "BTCUSDT")
        self.assertEqual(parsed.interval_start.tzinfo, timezone.utc)
        with self.assertRaises(ValidationError):
            parsed.close = 1.0

    def test_invalid_ohlc_and_non_finite_or_negative_values_are_rejected(self):
        for updates in (
            {"high": 99.0}, {"low": 103.0}, {"high": 90.0, "low": 95.0},
            {"open": float("nan")}, {"volume": -1.0}, {"amount": float("inf")},
        ):
            with self.subTest(updates=updates):
                with self.assertRaises(ValidationError):
                    CanonicalCandle.model_validate(candle(**updates))

    def test_naive_timestamps_are_rejected(self):
        with self.assertRaises(ValidationError):
            CanonicalCandle.model_validate(candle(interval_start=datetime(2026, 1, 1)))

    def test_forming_candle_is_rejected_from_snapshot(self):
        with self.assertRaisesRegex(ValueError, "Forming"):
            validate_candle_snapshot([candle(is_closed=False)])

    def test_duplicate_and_out_of_order_intervals_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            validate_candle_snapshot([candle(), candle()])
        with self.assertRaisesRegex(ValueError, "ordered"):
            validate_candle_snapshot([candle(1), candle(0)])

    def test_mixed_symbol_timeframe_and_provider_are_rejected(self):
        cases = (
            ({"symbol": "ETHUSDT"}, "Mixed symbols"),
            ({"timeframe": "15m", "interval_end": BASE + timedelta(hours=1, minutes=15)}, "Mixed timeframes"),
            ({"provider": "twelve_data"}, "Mixed providers"),
        )
        for change, message in cases:
            with self.subTest(message=message):
                with self.assertRaisesRegex(ValueError, message):
                    validate_candle_snapshot([candle(), candle(1, **change)])

    def test_missing_intervals_are_reported_without_synthetic_candles(self):
        result = validate_candle_snapshot([candle(0), candle(2)])
        self.assertEqual(len(result.candles), 2)
        self.assertEqual(result.missing_intervals, (BASE + timedelta(hours=1),))
        self.assertIn("missing_intervals", result.quality_flags)

    def test_overlapping_or_misaligned_intervals_are_rejected(self):
        malformed = candle(
            1, interval_start=BASE + timedelta(minutes=30),
            interval_end=BASE + timedelta(hours=1, minutes=30),
        )
        with self.assertRaises(ValidationError):
            CanonicalCandle.model_validate(malformed)

    def test_stale_snapshot_is_rejected_when_policy_is_supplied(self):
        with self.assertRaisesRegex(ValueError, "stale"):
            validate_candle_snapshot(
                [candle()], max_staleness=timedelta(minutes=5),
                as_of=BASE + timedelta(hours=2),
            )


if __name__ == "__main__":
    unittest.main()
