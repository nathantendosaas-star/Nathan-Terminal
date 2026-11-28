from datetime import datetime, timedelta, timezone

import pytest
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


def test_valid_candle_normalizes_utc_and_is_immutable():
    parsed = CanonicalCandle.model_validate(candle())
    assert parsed.symbol == "BTCUSDT"
    assert parsed.interval_start.tzinfo == timezone.utc
    with pytest.raises(ValidationError):
        parsed.close = 1.0


@pytest.mark.parametrize("updates", [
    {"high": 99.0}, {"low": 103.0}, {"high": 90.0, "low": 95.0},
    {"open": float("nan")}, {"volume": -1.0}, {"amount": float("inf")},
])
def test_invalid_ohlc_and_non_finite_or_negative_values_are_rejected(updates):
    with pytest.raises(ValidationError):
        CanonicalCandle.model_validate(candle(**updates))


def test_naive_timestamps_are_rejected():
    with pytest.raises(ValidationError):
        CanonicalCandle.model_validate(candle(interval_start=datetime(2026, 1, 1)))


def test_forming_candle_is_rejected_from_snapshot():
    with pytest.raises(ValueError, match="Forming"):
        validate_candle_snapshot([candle(is_closed=False)])


def test_duplicate_and_out_of_order_intervals_are_rejected():
    with pytest.raises(ValueError, match="Duplicate"):
        validate_candle_snapshot([candle(), candle()])
    with pytest.raises(ValueError, match="ordered"):
        validate_candle_snapshot([candle(1), candle(0)])


def test_mixed_symbol_timeframe_and_provider_are_rejected():
    for change, message in [
        ({"symbol": "ETHUSDT"}, "Mixed symbols"),
        ({"timeframe": "15m", "interval_end": BASE + timedelta(minutes=15)}, "Mixed timeframes"),
        ({"provider": "twelve_data"}, "Mixed providers"),
    ]:
        with pytest.raises(ValueError, match=message):
            validate_candle_snapshot([candle(), candle(1, **change)])


def test_missing_intervals_are_reported_without_synthetic_candles():
    result = validate_candle_snapshot([candle(0), candle(2)])
    assert len(result.candles) == 2
    assert result.missing_intervals == (BASE + timedelta(hours=1),)
    assert "missing_intervals" in result.quality_flags


def test_overlapping_or_misaligned_intervals_are_rejected():
    malformed = candle(1, interval_start=BASE + timedelta(minutes=30),
                        interval_end=BASE + timedelta(hours=1, minutes=30))
    with pytest.raises(ValidationError):
        CanonicalCandle.model_validate(malformed)


def test_stale_snapshot_is_rejected_when_policy_is_supplied():
    with pytest.raises(ValueError, match="stale"):
        validate_candle_snapshot(
            [candle()], max_staleness=timedelta(minutes=5),
            as_of=BASE + timedelta(hours=2),
        )
