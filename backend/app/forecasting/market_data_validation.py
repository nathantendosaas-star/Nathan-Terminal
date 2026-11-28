"""Strict, provider-agnostic validation for observed market candles.

This module deliberately lives beside the existing forecasting package rather
than introducing a duplicate services/forecasting tree. Provider adapters must
normalize into this contract before encoding.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


_INTERVALS = {
    "1m": timedelta(minutes=1), "3m": timedelta(minutes=3),
    "5m": timedelta(minutes=5), "15m": timedelta(minutes=15),
    "30m": timedelta(minutes=30), "45m": timedelta(minutes=45),
    "1h": timedelta(hours=1), "2h": timedelta(hours=2),
    "4h": timedelta(hours=4), "6h": timedelta(hours=6),
    "8h": timedelta(hours=8), "12h": timedelta(hours=12),
    "1d": timedelta(days=1), "3d": timedelta(days=3),
    "1w": timedelta(weeks=1),
}


def parse_utc(value: datetime | str) -> datetime:
    """Parse an ISO timestamp and normalize it to aware UTC."""
    parsed = value if isinstance(value, datetime) else datetime.fromisoformat(
        str(value).replace("Z", "+00:00")
    )
    if parsed.tzinfo is None:
        raise ValueError("Timestamps must include a timezone.")
    return parsed.astimezone(timezone.utc)



def _is_aligned(start: datetime, timeframe: str) -> bool:
    if timeframe.endswith("m"):
        minutes = int(timeframe[:-1])
        return start.second == 0 and start.microsecond == 0 and start.minute % minutes == 0
    if timeframe.endswith("h"):
        hours = int(timeframe[:-1])
        return start.minute == 0 and start.second == 0 and start.microsecond == 0 and start.hour % hours == 0
    if timeframe == "1d":
        return start.hour == start.minute == start.second == start.microsecond == 0
    if timeframe == "3d":
        epoch_day = (start.date() - datetime(1970, 1, 1, tzinfo=timezone.utc).date()).days
        return epoch_day % 3 == 0 and start.hour == start.minute == start.second == start.microsecond == 0
    if timeframe == "1w":
        return start.weekday() == 0 and start.hour == start.minute == start.second == start.microsecond == 0
    if timeframe == "1M":
        return start.day == 1 and start.hour == start.minute == start.second == start.microsecond == 0
    return False

def interval_duration(timeframe: str, start: datetime | None = None) -> timedelta:
    if timeframe in _INTERVALS:
        return _INTERVALS[timeframe]
    if timeframe == "1M":
        if start is None:
            raise ValueError("Monthly interval calculation requires its start.")
        next_month = start.month % 12 + 1
        next_year = start.year + (1 if start.month == 12 else 0)
        end = start.replace(year=next_year, month=next_month, day=1)
        return end - start
    raise ValueError(f"Unsupported timeframe: {timeframe}")


class CanonicalCandle(BaseModel):
    """A normalized observed candle; never a raw provider event."""
    model_config = ConfigDict(extra="forbid", frozen=True)

    symbol: str = Field(min_length=1, max_length=40)
    provider: str = Field(min_length=1, max_length=40)
    timeframe: str = Field(min_length=1, max_length=8)
    interval_start: datetime
    interval_end: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float | None = None
    amount: float | None = None
    price_unit: str | None = None
    volume_unit: str | None = None
    is_closed: bool
    source_timestamp: datetime
    received_at: datetime
    quality_flags: tuple[str, ...] = ()

    @field_validator("interval_start", "interval_end", "source_timestamp", "received_at")
    @classmethod
    def utc_timestamps(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("Timestamps must include a timezone.")
        return value.astimezone(timezone.utc)

    @field_validator("symbol", "provider")
    @classmethod
    def normalized_identifiers(cls, value: str) -> str:
        normalized = value.strip().upper()
        if not normalized:
            raise ValueError("Identifier cannot be blank.")
        return normalized

    @field_validator("timeframe")
    @classmethod
    def valid_timeframe(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("Timeframe cannot be blank.")
        return normalized

    @model_validator(mode="after")
    def validate_candle(self) -> "CanonicalCandle":
        values = (self.open, self.high, self.low, self.close)
        if not all(math.isfinite(value) and value > 0 for value in values):
            raise ValueError("OHLC prices must be finite and greater than zero.")
        if self.high < max(self.open, self.close):
            raise ValueError("high must be >= max(open, close).")
        if self.low > min(self.open, self.close):
            raise ValueError("low must be <= min(open, close).")
        if self.high < self.low:
            raise ValueError("high must be >= low.")
        for name, value in (("volume", self.volume), ("amount", self.amount)):
            if value is not None and (not math.isfinite(value) or value < 0):
                raise ValueError(f"{name} must be finite and non-negative.")
        if self.interval_end <= self.interval_start:
            raise ValueError("interval_end must be after interval_start.")
        if self.source_timestamp < self.interval_start:
            raise ValueError("source_timestamp cannot precede interval_start.")
        if self.received_at < self.interval_start:
            raise ValueError("received_at cannot precede interval_start.")
        if not _is_aligned(self.interval_start, self.timeframe):
            raise ValueError("interval_start is not aligned to the declared timeframe schedule.")
        expected_end = self.interval_start + interval_duration(self.timeframe, self.interval_start)
        if self.interval_end != expected_end:
            raise ValueError("interval_end does not match the declared timeframe.")
        return self


class SnapshotValidation(BaseModel):
    model_config = ConfigDict(frozen=True)
    candles: tuple[CanonicalCandle, ...]
    missing_intervals: tuple[datetime, ...] = ()
    quality_flags: tuple[str, ...] = ()
    observed_from: datetime
    observed_to: datetime
    last_closed_candle_at: datetime
    snapshot_created_at: datetime


def validate_candle_snapshot(
    records: Iterable[CanonicalCandle | dict[str, Any]],
    *,
    max_staleness: timedelta | None = None,
    as_of: datetime | None = None,
) -> SnapshotValidation:
    """Validate one ordered instrument/timeframe snapshot.

    Gaps are reported, not filled. Input order is required to be chronological;
    duplicate or out-of-order intervals are rejected rather than silently sorted.
    """
    candles = tuple(
        item if isinstance(item, CanonicalCandle) else CanonicalCandle.model_validate(item)
        for item in records
    )
    if not candles:
        raise ValueError("At least one candle is required.")
    symbol = candles[0].symbol
    timeframe = candles[0].timeframe
    provider = candles[0].provider
    for candle in candles:
        if candle.symbol != symbol:
            raise ValueError("Mixed symbols are not allowed in one snapshot.")
        if candle.timeframe != timeframe:
            raise ValueError("Mixed timeframes are not allowed in one snapshot.")
        if candle.provider != provider:
            raise ValueError("Mixed providers are not allowed in one snapshot.")
        if not candle.is_closed:
            raise ValueError("Forming candles cannot enter an observed snapshot.")

    starts = [c.interval_start for c in candles]
    if starts != sorted(starts):
        raise ValueError("Candles must already be ordered by interval_start.")
    if len(set(starts)) != len(starts):
        raise ValueError("Duplicate candle intervals are not allowed.")

    gaps: list[datetime] = []
    for previous, current in zip(candles, candles[1:]):
        expected = previous.interval_end
        while expected < current.interval_start:
            gaps.append(expected)
            expected += interval_duration(timeframe, expected)
        if expected != current.interval_start:
            raise ValueError("Candle intervals overlap or do not align to timeframe.")

    latest = candles[-1]
    now = parse_utc(as_of) if as_of is not None else latest.received_at
    if max_staleness is not None:
        if max_staleness.total_seconds() < 0:
            raise ValueError("max_staleness cannot be negative.")
        age = now - latest.interval_end
        if age > max_staleness:
            raise ValueError("Snapshot is stale.")
    flags = sorted({flag for candle in candles for flag in candle.quality_flags})
    if gaps:
        flags.append("missing_intervals")
    return SnapshotValidation(
        candles=candles,
        missing_intervals=tuple(gaps),
        quality_flags=tuple(sorted(set(flags))),
        observed_from=candles[0].interval_start,
        observed_to=latest.interval_end,
        last_closed_candle_at=latest.interval_end,
        snapshot_created_at=max(c.received_at for c in candles),
    )
