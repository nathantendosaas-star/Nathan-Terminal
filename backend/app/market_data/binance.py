"""Binance public spot-market candle adapter.

Only public market data is requested; no API key or trading permission is needed.
"""
import asyncio
from datetime import datetime, timezone
import logging
import re
from typing import Any

import httpx
from fastapi import HTTPException

logger = logging.getLogger(__name__)

BINANCE_KLINES_URLS = tuple(
    f"https://{host}/api/v3/klines"
    for host in (
        "api.binance.com",
        "api1.binance.com",
        "api2.binance.com",
        "api3.binance.com",
        "api4.binance.com",
        "data-api.binance.vision",
    )
)


async def _get_binance_page(client: httpx.AsyncClient, params: dict[str, Any]) -> list:
    """Try Binance's public market-data edges before declaring the provider down."""
    timed_out = 0
    last_status: int | None = None
    for url in BINANCE_KLINES_URLS:
        try:
            response = await asyncio.wait_for(client.get(url, params=params), timeout=3.5)
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, list):
                raise HTTPException(status_code=502, detail="Binance returned an unexpected candle payload.")
            return payload
        except (httpx.TimeoutException, asyncio.TimeoutError):
            timed_out += 1
            logger.warning("Binance market-data edge timed out: host=%s", url.split("/")[2])
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            last_status = status
            logger.warning("Binance market-data edge rejected request: host=%s status=%s", url.split("/")[2], status)
            if status == 400:
                raise HTTPException(status_code=404, detail="Binance does not recognize this symbol or interval.") from exc
            # Binance can reject individual edges due to regional routing, edge
            # throttling, or temporary maintenance. Try another public edge.
            if status not in (403, 418, 429, 451) and status < 500:
                raise HTTPException(status_code=502, detail=f"Binance rejected the market-data request (HTTP {status}).") from exc
        except httpx.HTTPError as exc:
            logger.warning("Binance market-data edge network failure: host=%s error=%s", url.split("/")[2], type(exc).__name__)
            continue

    logger.error(
        "All Binance market-data edges failed: attempted=%s timeouts=%s last_http_status=%s",
        len(BINANCE_KLINES_URLS), timed_out, last_status,
    )
    if timed_out == len(BINANCE_KLINES_URLS):
        raise HTTPException(status_code=504, detail="All Binance market-data endpoints timed out.")
    if last_status in (418, 429):
        raise HTTPException(status_code=503, detail="Binance market-data endpoints are rate-limited. Retry shortly.")
    if last_status in (403, 451):
        raise HTTPException(status_code=503, detail="Binance market data is unavailable from the current network region.")
    raise HTTPException(status_code=503, detail="All Binance public market-data endpoints are temporarily unavailable.")
ALLOWED_INTERVALS = {
    "1m", "3m", "5m", "15m", "30m",
    "1h", "2h", "4h", "6h", "8h", "12h",
    "1d", "3d", "1w", "1M",
}


def _utc_iso(milliseconds: int) -> str:
    return datetime.fromtimestamp(milliseconds / 1000, tz=timezone.utc).isoformat()


async def get_binance_candles(symbol: str, interval: str = "1h", limit: int = 100) -> list[dict[str, Any]]:
    normalized_symbol = symbol.upper().replace("/", "").replace("-", "")
    if not re.fullmatch(r"[A-Z0-9]{5,20}", normalized_symbol):
        raise HTTPException(status_code=422, detail="Invalid symbol. Use a pair such as BTCUSDT.")
    if interval not in ALLOWED_INTERVALS:
        raise HTTPException(status_code=422, detail=f"Unsupported interval: {interval}.")
    if not 1 <= limit <= 10080:
        raise HTTPException(status_code=422, detail="Limit must be between 1 and 10080.")

    try:
        payload = []
        remaining = limit
        end_time = None
        async with httpx.AsyncClient(timeout=httpx.Timeout(5.0, connect=2.0)) as client:
            batches = []
            while remaining > 0:
                page_limit = min(1000, remaining)
                params = {"symbol": normalized_symbol, "interval": interval, "limit": page_limit}
                if end_time is not None:
                    params["endTime"] = end_time
                page = await _get_binance_page(client, params)
                if not page:
                    break
                batches.insert(0, page)
                remaining -= len(page)
                if len(page) < page_limit:
                    break
                end_time = int(page[0][0]) - 1
            payload = [row for batch in batches for row in batch]
    except HTTPException:
        raise
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(status_code=502, detail="Unable to retrieve valid data from Binance.") from exc
    if not isinstance(payload, list):
        raise HTTPException(status_code=502, detail="Binance returned an unexpected candle payload.")

    candles = []
    for row in payload:
        if not isinstance(row, list) or len(row) < 7:
            continue
        try:
            candles.append({
                "time": _utc_iso(int(row[0])),
                "close_time": _utc_iso(int(row[6])),
                "open": float(row[1]),
                "high": float(row[2]),
                "low": float(row[3]),
                "close": float(row[4]),
                "volume": float(row[5]),
            })
        except (TypeError, ValueError, OverflowError):
            continue

    if not candles:
        raise HTTPException(status_code=404, detail="No candles were returned for this market.")
    return candles
