"""Deterministic numerical context encoder for the Gemini forecasting path.

This is not the learned Kronos BSQ tokenizer. It consumes validated,
closed canonical candles and emits versioned, reproducible numerical features.
"""
from __future__ import annotations

import hashlib
import json
import math
from datetime import timedelta
from statistics import median, pstdev
from typing import Any

from pydantic import BaseModel, ConfigDict

from app.forecasting.market_data_validation import (
    CanonicalCandle,
    SnapshotValidation,
    validate_candle_snapshot,
)

SCHEMA_VERSION = "market-context.v1"
FEATURE_VERSION = "ohlcv-features.v1"
DEFAULT_LOOKBACK = 128
MIN_LOOKBACK = 1
MAX_LOOKBACK = 256
DEFAULT_PAYLOAD_BYTES = 64_000


class MarketContext(BaseModel):
    model_config = ConfigDict(frozen=True)

    schema_version: str
    feature_version: str
    symbol: str
    provider: str
    timeframe: str
    price_unit: str | None
    volume_unit: str | None
    observed_from: str
    observed_to: str
    snapshot_created_at: str
    last_closed_candle_at: str
    candles: tuple[dict[str, Any], ...]
    data_quality: dict[str, Any]
    freshness: dict[str, Any]
    missing_intervals: tuple[str, ...]
    snapshot_hash: str
    serialized_bytes: int


def _round(value: float | None, digits: int = 10) -> float | None:
    if value is None:
        return None
    if not math.isfinite(value):
        raise ValueError("Feature calculation produced a non-finite value.")
    return round(value, digits)


def _safe_div(numerator: float, denominator: float) -> float | None:
    return numerator / denominator if denominator else None


def _canonical_snapshot_payload(snapshot: SnapshotValidation) -> dict[str, Any]:
    records = []
    for candle in snapshot.candles:
        records.append({
            "symbol": candle.symbol,
            "provider": candle.provider,
            "timeframe": candle.timeframe,
            "interval_start": candle.interval_start.isoformat(),
            "interval_end": candle.interval_end.isoformat(),
            "open": candle.open, "high": candle.high,
            "low": candle.low, "close": candle.close,
            "volume": candle.volume, "amount": candle.amount,
            "price_unit": candle.price_unit, "volume_unit": candle.volume_unit,
            "is_closed": candle.is_closed,
            "source_timestamp": candle.source_timestamp.isoformat(),
            "received_at": candle.received_at.isoformat(),
            "quality_flags": list(candle.quality_flags),
        })
    return {"schema_version": SCHEMA_VERSION, "feature_version": FEATURE_VERSION, "candles": records}


def _features(candles: tuple[CanonicalCandle, ...]) -> list[dict[str, Any]]:
    closes = [c.close for c in candles]
    rows: list[dict[str, Any]] = []
    for index, candle in enumerate(candles):
        previous = closes[index - 1] if index else None
        returns = [
            (closes[j] / closes[j - 1]) - 1
            for j in range(1, index + 1)
        ]
        log_returns = [
            math.log(closes[j] / closes[j - 1])
            for j in range(1, index + 1)
        ]
        body = candle.close - candle.open
        span = candle.high - candle.low
        upper_wick = candle.high - max(candle.open, candle.close)
        lower_wick = min(candle.open, candle.close) - candle.low
        recent_returns = returns[-10:]
        recent_closes = closes[max(0, index - 19):index + 1]
        prior_volume = [c.volume for c in candles[max(0, index - 19):index] if c.volume is not None]
        relative_volume = None
        if candle.volume is not None and prior_volume:
            baseline = sum(prior_volume) / len(prior_volume)
            relative_volume = _safe_div(candle.volume, baseline)
        volume_change = None
        if index and candle.volume is not None and candles[index - 1].volume is not None:
            volume_change = _safe_div(
                candle.volume - candles[index - 1].volume,
                candles[index - 1].volume,
            )
        row = {
            "interval_start": candle.interval_start.isoformat(),
            "interval_end": candle.interval_end.isoformat(),
            "open": _round(candle.open), "high": _round(candle.high),
            "low": _round(candle.low), "close": _round(candle.close),
            "volume": _round(candle.volume), "amount": _round(candle.amount),
            "return_pct": _round(returns[-1] * 100 if returns else None),
            "log_return": _round(log_returns[-1] if log_returns else None),
            "body_return_pct": _round(_safe_div(body, candle.open) * 100 if candle.open else None),
            "range_pct": _round(_safe_div(span, candle.close) * 100),
            "upper_wick_pct_of_range": _round(_safe_div(upper_wick, span) * 100),
            "lower_wick_pct_of_range": _round(_safe_div(lower_wick, span) * 100),
            "rolling_return_volatility_10": _round(pstdev(recent_returns) if len(recent_returns) >= 2 else None),
            "rolling_mean_return_10": _round(sum(recent_returns) / len(recent_returns) if recent_returns else None),
            "rolling_median_return_10": _round(median(recent_returns) if recent_returns else None),
            "relative_volume_20": _round(relative_volume),
            "volume_change_pct": _round(volume_change * 100 if volume_change is not None else None),
            "distance_sma_20_pct": _round(_safe_div(candle.close - sum(recent_closes[-20:]) / 20, sum(recent_closes[-20:]) / 20) * 100 if len(recent_closes) >= 20 else None),
            "distance_sma_50_pct": None,
            "momentum_5_pct": _round(_safe_div(candle.close - closes[index - 5], closes[index - 5]) * 100 if index >= 5 else None),
            "momentum_10_pct": _round(_safe_div(candle.close - closes[index - 10], closes[index - 10]) * 100 if index >= 10 else None),
            "momentum_20_pct": _round(_safe_div(candle.close - closes[index - 20], closes[index - 20]) * 100 if index >= 20 else None),
            "is_closed": candle.is_closed,
            "quality_flags": list(candle.quality_flags),
        }
        if index >= 49:
            sma50 = sum(closes[index - 49:index + 1]) / 50
            row["distance_sma_50_pct"] = _round(_safe_div(candle.close - sma50, sma50) * 100)
        rows.append(row)
    return rows


class MarketContextEncoder:
    """Encode one instrument/timeframe snapshot into bounded deterministic context."""

    def __init__(
        self, *, lookback: int = DEFAULT_LOOKBACK,
        max_payload_bytes: int = DEFAULT_PAYLOAD_BYTES,
        max_staleness_seconds: float | None = None,
    ):
        if not MIN_LOOKBACK <= lookback <= MAX_LOOKBACK:
            raise ValueError(f"lookback must be between {MIN_LOOKBACK} and {MAX_LOOKBACK}.")
        if max_payload_bytes < 1024:
            raise ValueError("max_payload_bytes must be at least 1024.")
        if max_staleness_seconds is not None and max_staleness_seconds < 0:
            raise ValueError("max_staleness_seconds cannot be negative.")
        self.lookback = lookback
        self.max_payload_bytes = max_payload_bytes
        self.max_staleness_seconds = max_staleness_seconds

    def encode(self, records: list[CanonicalCandle | dict[str, Any]]) -> MarketContext:
        normalized_records = [
            item if isinstance(item, CanonicalCandle) else CanonicalCandle.model_validate(item)
            for item in records
        ]
        snapshot = validate_candle_snapshot(
            normalized_records,
            max_staleness=(
                timedelta(seconds=self.max_staleness_seconds)
                if self.max_staleness_seconds is not None else None
            ),
            as_of=max(c.received_at for c in normalized_records) if normalized_records else None,
        )
        selected = snapshot.candles[-self.lookback:]
        selected_snapshot = snapshot.model_copy(update={
            "candles": selected,
            "observed_from": selected[0].interval_start,
            "observed_to": selected[-1].interval_end,
            "last_closed_candle_at": selected[-1].interval_end,
            "snapshot_created_at": max(c.received_at for c in selected),
        })
        payload = _canonical_snapshot_payload(selected_snapshot)
        canonical_json = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False)
        snapshot_hash = hashlib.sha256(canonical_json.encode("utf-8")).hexdigest()
        first = selected[0]
        features = _features(selected)
        context_data = {
            "schema_version": SCHEMA_VERSION,
            "feature_version": FEATURE_VERSION,
            "symbol": first.symbol,
            "provider": first.provider,
            "timeframe": first.timeframe,
            "price_unit": first.price_unit,
            "volume_unit": first.volume_unit,
            "observed_from": selected[0].interval_start.isoformat(),
            "observed_to": selected[-1].interval_end.isoformat(),
            "snapshot_created_at": selected_snapshot.snapshot_created_at.isoformat(),
            "last_closed_candle_at": selected[-1].interval_end.isoformat(),
            "candles": features,
            "data_quality": {
                "candle_count": len(selected),
                "closed_candle_count": len(selected),
                "quality_flags": list(snapshot.quality_flags),
                "has_missing_intervals": bool(snapshot.missing_intervals),
                "volume_available_count": sum(c.volume is not None for c in selected),
                "amount_available_count": sum(c.amount is not None for c in selected),
            },
            "freshness": {
                "measured_at": selected_snapshot.snapshot_created_at.isoformat(),
                "latest_candle_end": selected[-1].interval_end.isoformat(),
                "age_seconds_at_receive": max(
                    0.0,
                    (selected_snapshot.snapshot_created_at - selected[-1].interval_end).total_seconds(),
                ),
                "staleness_limit_seconds": self.max_staleness_seconds,
                "status": (
                    "unassessed" if self.max_staleness_seconds is None
                    else "fresh" if (
                        selected_snapshot.snapshot_created_at - selected[-1].interval_end
                    ).total_seconds() <= self.max_staleness_seconds
                    else "stale"
                ),
            },
            "missing_intervals": [item.isoformat() for item in snapshot.missing_intervals],
            "snapshot_hash": snapshot_hash,
        }
        serialized = json.dumps(context_data, sort_keys=True, separators=(",", ":"), allow_nan=False)
        size = len(serialized.encode("utf-8"))
        if size > self.max_payload_bytes:
            raise ValueError(
                f"Encoded context is {size} bytes, exceeding the {self.max_payload_bytes}-byte limit."
            )
        context_data["serialized_bytes"] = size
        return MarketContext(**context_data)
