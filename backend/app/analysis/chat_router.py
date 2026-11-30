"""Conversational Gemini market assistant with live provider, price-history and RSS context."""
import asyncio
from datetime import datetime, timezone
import logging
import os
from typing import Literal

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.market_data.binance import get_binance_candles
from app.market_data.twelve_data import get_twelve_data_candles
from app.market_data.technical import calculate_technical_analysis
from app.market_data.cache import read_cache
from app.news.router import get_news
from app.auth.router import get_setting, set_setting

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/analysis/chat", tags=["AI market chat"])
GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/models"
MAX_HISTORY_MESSAGES = 12
GEMINI_GENERATION_CONFIG = {"maxOutputTokens": 1800}
GEMINI_MODELS = ("gemini-3.6-flash", "gemini-3.5-flash-lite")
DEFAULT_MARKET_CHAT_MODEL = "gemini-3.5-flash-lite"


def get_market_chat_model() -> str:
    selected = get_setting("gemini_market_chat_model", DEFAULT_MARKET_CHAT_MODEL).strip()
    return selected if selected in GEMINI_MODELS else DEFAULT_MARKET_CHAT_MODEL


class ChatModelSelection(BaseModel):
    model: Literal["gemini-3.6-flash", "gemini-3.5-flash-lite"]


class ChatMessage(BaseModel):
    role: Literal["user", "model"]
    content: str = Field(min_length=1, max_length=4000)


class MarketChatRequest(BaseModel):
    symbol: str = Field(min_length=1, max_length=30)
    provider: Literal["binance", "twelvedata"] = "binance"
    interval: str = Field(default="1h", min_length=2, max_length=4)
    message: str = Field(min_length=1, max_length=2000)
    history: list[ChatMessage] = Field(default_factory=list, max_length=MAX_HISTORY_MESSAGES)


@router.get("/status")
async def market_chat_status() -> dict:
    return {"provider": "Google Gemini API", "configured": bool(os.getenv("GEMINI_API_KEY", "").strip()), "model": get_market_chat_model(), "market_chat_model": get_market_chat_model(), "models": list(GEMINI_MODELS)}


@router.put("/model")
async def select_market_chat_model(selection: ChatModelSelection) -> dict:
    if not os.getenv("GEMINI_API_KEY", "").strip():
        raise HTTPException(status_code=503, detail="Gemini is not configured. Set GEMINI_API_KEY on the backend.")
    set_setting("gemini_market_chat_model", selection.model)
    return {"model": selection.model, "saved": True}


def _normalize_symbol(symbol: str, provider: str) -> str:
    return symbol.strip().upper() if provider == "twelvedata" else symbol.upper().replace("/", "").replace("-", "")


async def _fetch_twelve_data_safely(symbol: str, interval: str, limit: int) -> tuple[list[dict], str | None]:
    """Fetch one Twelve Data series without letting provider failure abort chat."""
    try:
        candles = await asyncio.wait_for(
            get_twelve_data_candles(symbol, interval=interval, limit=limit),
            timeout=12.0,
        )
        return candles, None
    except asyncio.TimeoutError:
        return [], f"Twelve Data timed out while retrieving {interval} candles."
    except HTTPException as exc:
        return [], f"Twelve Data could not provide {interval} candles (HTTP {exc.status_code})."
    except Exception as exc:
        logger.warning("Twelve Data %s context unavailable: %s", interval, type(exc).__name__)
        return [], f"Twelve Data {interval} candles are temporarily unavailable."


async def _fetch_binance_safely(symbol: str, interval: str, limit: int) -> tuple[list[dict], str | None, bool]:
    """Keep chat available through Binance outages by using explicitly stale cached candles."""
    try:
        candles = await asyncio.wait_for(
            get_binance_candles(symbol, interval=interval, limit=limit),
            timeout=30.0,
        )
        return candles, None, False
    except Exception as exc:
        if isinstance(exc, HTTPException):
            reason = f"Binance {interval} candles unavailable (HTTP {exc.status_code})."
        elif isinstance(exc, asyncio.TimeoutError):
            reason = f"Binance {interval} candle request timed out."
        else:
            logger.warning("Binance %s context unavailable: %s", interval, type(exc).__name__)
            reason = f"Binance {interval} candles are temporarily unavailable."
        try:
            cached, fetched_at = read_cache("binance", symbol, interval)
        except Exception as cache_exc:
            logger.warning("Binance cache read failed: %s", type(cache_exc).__name__)
            cached, fetched_at = [], None
        if cached:
            age = f" (cache fetched {fetched_at.isoformat()})" if fetched_at else ""
            return cached[-limit:], reason + " Using the last cached candles" + age + ".", True
        return [], reason, False


async def _fetch_yahoo_daily(symbol: str, limit: int = 5) -> tuple[list[dict], str | None]:
    """Read-only daily OHLC fallback from Yahoo Finance when primary market APIs fail."""
    normalized = symbol.upper().replace("/", "").replace("-", "")
    if normalized.endswith("USDT"):
        yahoo_symbol = f"{normalized[:-4]}-USD"
    elif normalized.endswith("USD") and len(normalized) > 3:
        yahoo_symbol = f"{normalized[:-3]}-USD"
    else:
        yahoo_symbol = normalized
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{yahoo_symbol}"
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(8.0, connect=4.0), headers={"User-Agent": "NathanTerminal/1.0"}) as client:
            response = await client.get(url, params={"range": "7d", "interval": "1d"})
            response.raise_for_status()
            payload = response.json()
        result = (payload.get("chart", {}).get("result") or [None])[0]
        if not isinstance(result, dict):
            return [], "Yahoo Finance did not return a daily quote for this symbol."
        timestamps = result.get("timestamp") or []
        quote = ((result.get("indicators") or {}).get("quote") or [{}])[0]
        rows = []
        for index, stamp in enumerate(timestamps):
            try:
                values = {key: (quote.get(key) or [])[index] for key in ("open", "high", "low", "close", "volume")}
                if any(value is None for value in values.values()):
                    continue
                rows.append({
                    "time": datetime.fromtimestamp(int(stamp), tz=timezone.utc).isoformat(),
                    "open": float(values["open"]),
                    "high": float(values["high"]),
                    "low": float(values["low"]),
                    "close": float(values["close"]),
                    "volume": float(values["volume"] or 0),
                })
            except (IndexError, TypeError, ValueError, OverflowError):
                continue
        rows.sort(key=lambda candle: candle["time"])
        return rows[-limit:], None if rows else "Yahoo Finance returned no valid daily candles."
    except httpx.TimeoutException:
        return [], "Yahoo Finance daily-price fallback timed out."
    except (httpx.HTTPError, ValueError, TypeError, AttributeError) as exc:
        logger.warning("Yahoo Finance daily fallback unavailable: %s", type(exc).__name__)
        return [], "Yahoo Finance daily-price fallback is temporarily unavailable."


def _twelve_data_symbol(symbol: str) -> str:
    """Convert common crypto quote pairs to Twelve Data's BASE/USD notation."""
    normalized = symbol.strip().upper().replace("/", "").replace("-", "")
    if normalized.endswith("USDT") and len(normalized) > 4:
        return f"{normalized[:-4]}/USD"
    if normalized.endswith("USD") and len(normalized) > 3:
        return f"{normalized[:-3]}/USD"
    return symbol.strip().upper()


async def _fetch_market_series(
    symbol: str, interval: str, limit: int, preferred_provider: str
) -> tuple[list[dict], str, bool, list[str]]:
    """Try both configured market-data providers for this symbol, then cache."""
    providers = ("binance", "twelvedata") if preferred_provider == "binance" else ("twelvedata", "binance")
    warnings: list[str] = []
    for provider in providers:
        try:
            if provider == "binance":
                candles, error, stale = await _fetch_binance_safely(symbol, interval, limit)
            else:
                candles, error = await _fetch_twelve_data_safely(_twelve_data_symbol(symbol), interval, limit)
                stale = False
                if error:
                    try:
                        cached, fetched_at = read_cache("twelvedata", _twelve_data_symbol(symbol), interval)
                    except Exception as cache_exc:
                        logger.warning("Twelve Data cache read failed: %s", type(cache_exc).__name__)
                        cached, fetched_at = [], None
                    if cached:
                        candles = cached[-limit:]
                        stale = True
                        error = error + (
                            f" Using the last cached Twelve Data candles ({fetched_at.isoformat()})."
                            if fetched_at else " Using the last cached Twelve Data candles."
                        )
            if candles:
                if error:
                    warnings.append(error)
                return candles, "Binance Spot" if provider == "binance" else "Twelve Data", stale, warnings
            if error:
                warnings.append(error)
        except Exception as exc:
            logger.warning("%s %s fallback failed: %s", provider, interval, type(exc).__name__)
            warnings.append(f"{provider} could not provide {interval} candles.")

    return [], "Unavailable", False, warnings


async def _market_context(symbol: str, provider: str, interval: str) -> dict:
    # Each interval has its own provider failover. A working daily endpoint must
    # remain usable even if the selected intraday endpoint is unavailable.
    (intraday, intraday_source, intraday_stale, intraday_warnings), (
        daily, daily_source, daily_stale, daily_warnings
    ) = await asyncio.gather(
        _fetch_market_series(symbol, interval, 72, provider),
        _fetch_market_series(symbol, "1d", 7, provider),
    )
    warnings = [*intraday_warnings, *daily_warnings]
    if not daily:
        yahoo_daily, yahoo_error = await _fetch_yahoo_daily(symbol, 7)
        if yahoo_daily:
            daily = yahoo_daily
            daily_source = "Yahoo Finance daily fallback"
            daily_stale = False
            warnings.append("Primary market APIs were unavailable for daily candles; using Yahoo Finance daily OHLC data.")
        elif yahoo_error:
            warnings.append(yahoo_error)

    price_candles = intraday or daily
    latest = price_candles[-1] if price_candles else None
    previous = price_candles[-2] if len(price_candles) > 1 else None
    daily_rows = []
    for index, candle in enumerate(daily):
        previous_close = daily[index - 1]["close"] if index else None
        daily_rows.append({
            "date_utc": candle["time"],
            "open": candle["open"],
            "high": candle["high"],
            "low": candle["low"],
            "close": candle["close"],
            "volume": candle["volume"],
            "change_percent_vs_previous_close": round((candle["close"] / previous_close - 1) * 100, 4) if previous_close else None,
        })
    selected_source = intraday_source if intraday else daily_source
    selected_stale = intraday_stale if intraday else daily_stale
    return {
        "provider": selected_source,
        "intraday_provider": intraday_source if intraday else None,
        "daily_provider": daily_source if daily else None,
        "symbol": _normalize_symbol(symbol, provider),
        "requested_interval": interval,
        "market_data_available": latest is not None,
        "market_data_warnings": warnings,
        "latest_available_price": latest["close"] if latest else None,
        "latest_price_timestamp_utc": latest["time"] if latest else None,
        "latest_price_interval_used": "requested interval" if intraday else ("1d fallback" if daily else None),
        "latest_price_note": (
            "This is a STALE cached OHLCV candle close, not a live quote. Verify its timestamp before relying on it."
            if latest and selected_stale else
            "This is the latest returned OHLCV candle close, not a guaranteed tick-by-tick quote."
            if latest and intraday else
            "This is a daily OHLC candle close from a fallback provider, not a live tick quote."
            if latest else
            "No current market candle could be retrieved. Do not infer or invent a current price."
        ),
        "previous_interval_close": previous["close"] if previous else None,
        "change_from_previous_interval_percent": round((latest["close"] / previous["close"] - 1) * 100, 4) if latest and previous and previous["close"] else None,
        "recent_daily_ohlcv": daily_rows,
        "technical_indicators": calculate_technical_analysis(intraday) if intraday else None,
        "recent_intraday_candles": intraday[-12:],
        "data_as_of_utc": latest["time"] if latest else datetime.now(timezone.utc).isoformat(),
    }


def _fallback_market_answer(symbol: str, market: dict, news_context: dict) -> str:
    """Build a transparent data-only answer when Gemini is temporarily unavailable."""
    lines = [f"Gemini is temporarily unavailable, so here is a data-based update for {symbol}."]
    daily = market.get("recent_daily_ohlcv") or []
    latest = daily[-1] if daily else None
    previous = daily[-2] if len(daily) > 1 else None
    if market.get("latest_available_price") is not None:
        price = float(market["latest_available_price"])
        source = market.get("provider") or "market-data provider"
        stamp = market.get("market_data_as_of_utc") or market.get("data_as_of_utc") or "timestamp unavailable"
        lines.append(f"Latest available candle close: {price:,.2f} USD, from {source}, timestamp {stamp} (UTC). This is not a live tick quote.")
    if latest:
        lines.append(
            f"Latest daily candle: open {latest['open']:,.2f}, high {latest['high']:,.2f}, "
            f"low {latest['low']:,.2f}, close {latest['close']:,.2f} USD."
        )
        if previous and previous.get("close"):
            change = (float(latest["close"]) / float(previous["close"]) - 1) * 100
            direction = "up" if change > 0 else "down" if change < 0 else "unchanged"
            lines.append(f"Compared with the previous daily close, {symbol} is {direction} {abs(change):.2f}%.")
    elif market.get("market_data_available"):
        change = market.get("change_from_previous_interval_percent")
        if change is not None:
            lines.append(f"On the requested interval, the latest candle is {change:+.2f}% versus the previous candle.")
    else:
        lines.append("I could not retrieve a current price from Binance, Twelve Data, the cache, or the daily fallback. I won't guess a quote.")
    warnings = market.get("market_data_warnings") or []
    if warnings:
        lines.append("Data notes: " + " ".join(str(item) for item in warnings[:3]))
    items = news_context.get("items") or []
    if items:
        lines.append("Recent related headlines:")
        for item in items[:3]:
            if not isinstance(item, dict):
                continue
            title = item.get("title") or item.get("headline")
            if title:
                publisher = item.get("source") or item.get("publisher") or "publisher not supplied"
                published = item.get("published_at") or item.get("published") or "time not supplied"
                lines.append(f"- {title} ({publisher}; {published})")
    else:
        lines.append("No related RSS headlines were available in this response.")
    lines.append("This is a source-based market snapshot, not personalized investment advice.")
    return "\n".join(lines)


def _system_instruction() -> str:
    return (
        "You are Nathan Terminal's general market research chat assistant. You are conversational, useful, "
        "and able to answer follow-up questions. This mode is NOT the chart-forecasting workflow: do not "
        "generate sequential forecasts or pretend to run the forecasting model. Use only the supplied market "
        "and news context plus the conversation. Answer questions about current available prices, daily OHLCV, "
        "recent price movement, technical context, and RSS news summaries. When summarizing news, identify the "
        "publisher and publication time when supplied, summarize what happened, and distinguish reported facts "
        "from possible market implications. Never claim a headline caused a price move unless evidence establishes "
        "that. Quote prices with their instrument, provider, and timestamp. The latest candle close is not a "
        "tick-level live quote; say so. If data is stale, incomplete, missing, or unavailable, state that clearly. "
        "Never invent prices, dates, headlines, sources, or market events. Market data may come from Binance, Twelve Data, or Yahoo Finance daily fallback; identify the actual source and timestamp supplied in context. If market_data_available is false, explicitly say live/current price data could not be retrieved, but still answer any parts supported by RSS news or prior conversation. Do not refuse the entire response just because a market-data provider timed out. If only daily candles are available, clearly label the price as a daily-candle value and explain the requested intraday data was unavailable. If a question is unrelated to the selected "
        "instrument, explain the available context limitation. Do not give personalized investment advice, guaranteed "
        "predictions, or direct buy/sell instructions. Do not place trades. Be concise by default and answer the "
        "specific question rather than forcing a chart-analysis template."
    )


@router.post("")
async def market_chat(request: MarketChatRequest) -> dict:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise HTTPException(status_code=503, detail="Gemini is not configured. Set GEMINI_API_KEY on the backend.")

    symbol = _normalize_symbol(request.symbol, request.provider)
    try:
        market = await _market_context(symbol, request.provider, request.interval)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=502, detail="Unable to assemble market data context.") from exc

    try:
        news = await get_news(symbol=symbol, category="all", q=None, limit=12)
        news_context = {
            "provider": news.get("provider"),
            "fetched_at": news.get("fetched_at"),
            "instrument": news.get("instrument"),
            "items": news.get("items", []),
            "disclaimer": news.get("disclaimer"),
        }
    except HTTPException as exc:
        news_context = {"unavailable": True, "reason": exc.detail, "items": []}

    model = get_market_chat_model()
    history = request.history[-MAX_HISTORY_MESSAGES:]
    contents = []
    for message in history:
        contents.append({"role": message.role, "parts": [{"text": message.content}]})
    contents.append({
        "role": "user",
        "parts": [{
            "text": (
                f"SELECTED INSTRUMENT: {symbol}\n"
                f"MARKET DATA CONTEXT (provider response; timestamps are UTC): {market}\n"
                f"RSS NEWS CONTEXT: {news_context}\n\n"
                f"USER MESSAGE: {request.message.strip()}"
            )
        }],
    })
    payload = {
        "systemInstruction": {"parts": [{"text": _system_instruction()}]},
        "contents": contents,
        "generationConfig": GEMINI_GENERATION_CONFIG,
    }
    retryable_statuses = {429, 500, 502, 503, 504}
    last_upstream_error: httpx.HTTPStatusError | None = None
    data = None
    for attempt in range(3):
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(45.0, connect=8.0)) as client:
                response = await client.post(
                    f"{GEMINI_BASE_URL}/{model}:generateContent",
                    headers={"x-goog-api-key": api_key},
                    json=payload,
                )
                response.raise_for_status()
                data = response.json()
            break
        except httpx.TimeoutException as exc:
            if attempt < 2:
                await asyncio.sleep(0.6 * (2 ** attempt))
                continue
            logger.warning("Gemini chat timed out after retries: model=%s", model)
            fallback_answer = _fallback_market_answer(symbol, market, news_context)
            return {
                "symbol": symbol, "provider": market["provider"], "model": model,
                "response_mode": "market_data_fallback",
                "generated_at": datetime.now(timezone.utc).isoformat(),
                "market_data_as_of": market["data_as_of_utc"],
                "market_data_available": market["market_data_available"],
                "market_data_warnings": market["market_data_warnings"],
                "news_fetched_at": news_context.get("fetched_at"),
                "news_available": bool(news_context.get("items")),
                "answer": fallback_answer,
                "disclaimer": "Gemini was unavailable. This deterministic response uses retrieved market/news data only; it is not investment advice.",
            }
        except httpx.HTTPStatusError as exc:
            last_upstream_error = exc
            status_code = exc.response.status_code
            try:
                provider_error = exc.response.json().get("error", {})
                provider_status = str(provider_error.get("status", ""))
                provider_message = str(provider_error.get("message", ""))[:500]
            except (ValueError, AttributeError):
                provider_status, provider_message = "", ""
            logger.warning(
                "Gemini chat attempt failed: model=%s attempt=%s http_status=%s provider_status=%s message=%s",
                model, attempt + 1, status_code, provider_status, provider_message,
            )
            if status_code in retryable_statuses and attempt < 2:
                await asyncio.sleep(0.6 * (2 ** attempt))
                continue
            if status_code in retryable_statuses:
                logger.error("Gemini unavailable after retries; returning market-data fallback: model=%s status=%s", model, status_code)
                fallback_answer = _fallback_market_answer(symbol, market, news_context)
                return {
                    "symbol": symbol, "provider": market["provider"], "model": model,
                    "response_mode": "market_data_fallback",
                    "generated_at": datetime.now(timezone.utc).isoformat(),
                    "market_data_as_of": market["data_as_of_utc"],
                    "market_data_available": market["market_data_available"],
                    "market_data_warnings": market["market_data_warnings"],
                    "news_fetched_at": news_context.get("fetched_at"),
                    "news_available": bool(news_context.get("items")),
                    "answer": fallback_answer,
                    "disclaimer": "Gemini was unavailable. This deterministic response uses retrieved market/news data only; it is not investment advice.",
                }
            if status_code in (401, 403):
                raise HTTPException(status_code=502, detail="Gemini rejected the configured API key or this project is not allowed to use the model. Check the key's project and Gemini API access.") from exc
            if status_code == 404:
                raise HTTPException(status_code=502, detail=f"Gemini model '{model}' was not found or is not enabled for generateContent on this API key.") from exc
            if status_code == 400:
                raise HTTPException(status_code=502, detail=f"Gemini rejected the chat request format: {provider_message or 'invalid request'}.") from exc
            raise HTTPException(status_code=502, detail=f"Gemini upstream request failed (HTTP {status_code}, {provider_status or 'provider error'}). Check backend logs for the provider message.") from exc
        except (httpx.HTTPError, ValueError) as exc:
            raise HTTPException(status_code=502, detail="Unable to retrieve a valid Gemini chat response.") from exc

    if data is None:
        if last_upstream_error:
            raise HTTPException(status_code=503, detail="Gemini is temporarily unavailable. Try again shortly.") from last_upstream_error
        raise HTTPException(status_code=502, detail="Gemini returned no valid chat payload.")

    candidates = data.get("candidates") or []
    parts = (candidates[0].get("content") or {}).get("parts") or [] if candidates else []
    answer = "\n".join(part.get("text", "") for part in parts if isinstance(part, dict)).strip()
    if not answer:
        raise HTTPException(status_code=502, detail="Gemini returned no chat response.")

    return {
        "symbol": symbol,
        "provider": market["provider"],
        "model": model,
        "response_mode": "gemini",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "market_data_as_of": market["data_as_of_utc"],
        "market_data_available": market["market_data_available"],
        "market_data_warnings": market["market_data_warnings"],
        "news_fetched_at": news_context.get("fetched_at"),
        "news_available": bool(news_context.get("items")),
        "answer": answer,
        "disclaimer": "Market information and AI summaries may be incomplete or delayed. Verify original reporting and provider data. Research only; not investment advice.",
    }
