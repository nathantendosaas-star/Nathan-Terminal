from datetime import datetime, timedelta, timezone

import pytest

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


def test_same_snapshot_and_feature_version_produce_same_context_and_hash():
    source = candles()
    encoder = MarketContextEncoder(lookback=60)
    first = encoder.encode(source)
    second = encoder.encode(source)
    assert first.model_dump(mode="json") == second.model_dump(mode="json")
    assert first.snapshot_hash == second.snapshot_hash


def test_context_contains_provenance_versions_and_canonical_timestamps():
    context = MarketContextEncoder().encode(candles())
    assert context.schema_version == "market-context.v1"
    assert context.feature_version == "ohlcv-features.v1"
    assert context.symbol == "BTCUSDT"
    assert context.provider == "BINANCE_SPOT"
    assert context.timeframe == "1h"
    assert context.last_closed_candle_at.endswith("+00:00")
    assert len(context.snapshot_hash) == 64


def test_feature_calculations_are_documented_and_price_relative():
    context = MarketContextEncoder(lookback=60).encode(candles())
    first = context.candles[0]
    last = context.candles[-1]
    assert first["return_pct"] is None
    assert last["return_pct"] == pytest.approx((0.5 / 129.3) * 100)
    assert last["momentum_5_pct"] is not None
    assert last["distance_sma_50_pct"] is not None
    assert last["range_pct"] > 0
    assert last["upper_wick_pct_of_range"] >= 0
    assert last["lower_wick_pct_of_range"] >= 0


def test_volume_missing_remains_null_not_zero():
    context = MarketContextEncoder().encode(candles(3, missing_volume=True))
    assert all(row["volume"] is None for row in context.candles)
    assert context.data_quality["volume_available_count"] == 0
    assert all(row["relative_volume_20"] is None for row in context.candles)


def test_lookback_is_bounded_and_recent_intervals_are_kept():
    context = MarketContextEncoder(lookback=10).encode(candles(30))
    assert len(context.candles) == 10
    assert context.candles[0]["interval_start"] == (BASE + timedelta(hours=20)).isoformat()
    assert context.candles[-1]["interval_start"] == (BASE + timedelta(hours=29)).isoformat()


def test_context_size_limit_fails_closed():
    with pytest.raises(ValueError, match="exceeding"):
        MarketContextEncoder(lookback=128, max_payload_bytes=1024).encode(candles(128))


def test_no_future_values_are_used_by_features_at_each_origin():
    original = candles(60)
    baseline = MarketContextEncoder(lookback=60).encode(original)
    changed_future = [dict(item) for item in original]
    changed_future[-1]["close"] += 1000
    changed_future[-1]["high"] += 1000
    changed_future[-1]["open"] += 1000
    changed = MarketContextEncoder(lookback=60).encode(changed_future)
    # Features at index 30 must not depend on any later candle.
    assert baseline.candles[30] == changed.candles[30]
