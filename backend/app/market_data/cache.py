"""Persistent seven-day OHLCV cache for provider-backed market data."""
from __future__ import annotations
import json
from datetime import datetime, timedelta, timezone
from typing import Any
from app.database import connect

CACHE_DAYS = 7
CACHE_FRESH_SECONDS = 45
MAX_PREFETCH_CANDLES = {"binance": 10080, "twelvedata": 5000}
INTERVAL_MINUTES = {"1m":1,"3m":3,"5m":5,"15m":15,"30m":30,"45m":45,"1h":60,"2h":120,"4h":240,"6h":360,"8h":480,"12h":720,"1d":1440,"3d":4320,"1w":10080}

def ensure_cache_schema() -> None:
    with connect() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS market_candle_cache (provider TEXT NOT NULL, symbol TEXT NOT NULL, interval TEXT NOT NULL, candles_json TEXT NOT NULL, fetched_at TEXT NOT NULL, PRIMARY KEY (provider, symbol, interval))""")

def prefetch_limit(interval: str, requested_limit: int, provider: str = "binance") -> int:
    minutes = INTERVAL_MINUTES.get(interval)
    if minutes is None:
        return min(MAX_PREFETCH_CANDLES.get(provider, 1000), max(1, requested_limit))
    seven_day_bars = (CACHE_DAYS * 24 * 60 + minutes - 1) // minutes
    return min(MAX_PREFETCH_CANDLES.get(provider, 1000), max(requested_limit, seven_day_bars))

def refresh_fetch_limit(interval: str, requested_limit: int, provider: str, cached: list[dict[str, Any]], *, now: datetime | None = None) -> int:
    """Prefetch history once, then fetch only bars missing since the newest cached candle."""
    full_limit = prefetch_limit(interval, requested_limit, provider)
    if len(cached) < requested_limit or not cached:
        return full_limit
    minutes = INTERVAL_MINUTES.get(interval)
    if minutes is None:
        return min(3, full_limit)
    current = now or datetime.now(timezone.utc)
    last = datetime.fromisoformat(str(cached[-1]["time"]).replace("Z", "+00:00"))
    if last.tzinfo is None:
        last = last.replace(tzinfo=timezone.utc)
    elapsed_minutes = max(0.0, (current - last.astimezone(timezone.utc)).total_seconds() / 60)
    missing_bars = int(elapsed_minutes // minutes) + 1
    provider_cap = MAX_PREFETCH_CANDLES.get(provider, 1000)
    return min(provider_cap, max(3, missing_bars + 2))


def merge_candles(existing: list[dict[str, Any]], incoming: list[dict[str, Any]], *, interval: str = "1h", now: datetime | None = None) -> list[dict[str, Any]]:
    current = now or datetime.now(timezone.utc)
    retention_days = 49 if interval == "1w" else (365 * 7 if interval == "1M" else CACHE_DAYS)
    cutoff = current - timedelta(days=retention_days)
    by_time: dict[str, dict[str, Any]] = {}
    for candle in [*existing, *incoming]:
        stamp = datetime.fromisoformat(str(candle["time"]).replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        stamp = stamp.astimezone(timezone.utc)
        if stamp >= cutoff:
            by_time[stamp.isoformat()] = candle
    return [by_time[key] for key in sorted(by_time)]

def read_cache(provider: str, symbol: str, interval: str) -> tuple[list[dict[str, Any]], datetime | None]:
    with connect() as conn:
        row = conn.execute("SELECT candles_json, fetched_at FROM market_candle_cache WHERE provider=? AND symbol=? AND interval=?", (provider, symbol, interval)).fetchone()
    if row is None:
        return [], None
    try:
        candles = json.loads(row["candles_json"])
        fetched_at = datetime.fromisoformat(str(row["fetched_at"]).replace("Z", "+00:00"))
        return (candles, fetched_at) if isinstance(candles, list) else ([], None)
    except (TypeError, ValueError, json.JSONDecodeError):
        return [], None

def write_cache(provider: str, symbol: str, interval: str, candles: list[dict[str, Any]]) -> list[dict[str, Any]]:
    existing, _ = read_cache(provider, symbol, interval)
    merged = merge_candles(existing, candles, interval=interval)
    payload = json.dumps(merged, separators=(",", ":"), allow_nan=False)
    with connect() as conn:
        conn.execute("""INSERT INTO market_candle_cache (provider,symbol,interval,candles_json,fetched_at) VALUES (?,?,?,?,?) ON CONFLICT (provider,symbol,interval) DO UPDATE SET candles_json=EXCLUDED.candles_json, fetched_at=EXCLUDED.fetched_at""", (provider, symbol, interval, payload, datetime.now(timezone.utc).isoformat()))
    return merged

def cache_is_fresh(fetched_at: datetime | None, *, now: datetime | None = None) -> bool:
    if fetched_at is None:
        return False
    current = now or datetime.now(timezone.utc)
    stamp = fetched_at if fetched_at.tzinfo else fetched_at.replace(tzinfo=timezone.utc)
    age = (current - stamp.astimezone(timezone.utc)).total_seconds()
    return 0 <= age <= CACHE_FRESH_SECONDS
