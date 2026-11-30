"""Conversational Gemini market assistant with live provider, price-history and RSS context."""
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
from app.news.router import get_news
from app.analysis.router import get_active_model

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/analysis/chat", tags=["AI market chat"])
GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/models"
MAX_HISTORY_MESSAGES = 12
GEMINI_GENERATION_CONFIG = {"maxOutputTokens": 1800}


class ChatMessage(BaseModel):
    role: Literal["user", "model"]
    content: str = Field(min_length=1, max_length=4000)


class MarketChatRequest(BaseModel):
    symbol: str = Field(min_length=1, max_length=30)
    provider: Literal["binance", "twelvedata"] = "binance"
    interval: str = Field(default="1h", min_length=2, max_length=4)
    message: str = Field(min_length=1, max_length=2000)
    history: list[ChatMessage] = Field(default_factory=list, max_length=MAX_HISTORY_MESSAGES)


def _normalize_symbol(symbol: str, provider: str) -> str:
    return symbol.strip().upper() if provider == "twelvedata" else symbol.upper().replace("/", "").replace("-", "")


async def _market_context(symbol: str, provider: str, interval: str) -> dict:
    if provider == "twelvedata":
        intraday = await get_twelve_data_candles(symbol, interval=interval, limit=72)
        daily = await get_twelve_data_candles(symbol, interval="1d", limit=5)
        source = "Twelve Data"
    else:
        intraday = await get_binance_candles(symbol, interval=interval, limit=72)
        daily = await get_binance_candles(symbol, interval="1d", limit=5)
        source = "Binance Spot"

    latest = intraday[-1]
    previous = intraday[-2] if len(intraday) > 1 else None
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
    return {
        "provider": source,
        "symbol": _normalize_symbol(symbol, provider),
        "requested_interval": interval,
        "latest_available_price": latest["close"],
        "latest_price_timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "latest_candle_open_time_utc": latest["time"],
        "latest_price_note": "This is the latest value in the most recently retrieved OHLCV candle, not a guaranteed tick-by-tick quote. The current candle may still be forming.",
        "previous_interval_close": previous["close"] if previous else None,
        "change_from_previous_interval_percent": round((latest["close"] / previous["close"] - 1) * 100, 4) if previous and previous["close"] else None,
        "recent_daily_ohlcv": daily_rows,
        "technical_indicators": calculate_technical_analysis(intraday),
        "recent_intraday_candles": intraday[-12:],
        "data_as_of_utc": datetime.now(timezone.utc).isoformat(),
    }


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
        "Never invent prices, dates, headlines, sources, or market events. If a question is unrelated to the selected "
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

    model = get_active_model()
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
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(45.0, connect=8.0)) as client:
            response = await client.post(
                f"{GEMINI_BASE_URL}/{model}:generateContent",
                headers={"x-goog-api-key": api_key},
                json=payload,
            )
            response.raise_for_status()
            data = response.json()
    except httpx.TimeoutException as exc:
        raise HTTPException(status_code=504, detail="Gemini market chat timed out. Try again.") from exc
    except httpx.HTTPStatusError as exc:
        status_code = exc.response.status_code
        try:
            provider_error = exc.response.json().get("error", {})
            provider_status = str(provider_error.get("status", ""))
            provider_message = str(provider_error.get("message", ""))[:500]
        except (ValueError, AttributeError):
            provider_status, provider_message = "", ""
        logger.error(
            "Gemini chat request failed: model=%s http_status=%s provider_status=%s message=%s",
            model, status_code, provider_status, provider_message,
        )
        if status_code in (401, 403):
            raise HTTPException(status_code=502, detail="Gemini rejected the configured API key or this project is not allowed to use the model. Check the key's project and Gemini API access.") from exc
        if status_code == 404:
            raise HTTPException(status_code=502, detail=f"Gemini model '{model}' was not found or is not enabled for generateContent on this API key.") from exc
        if status_code == 400:
            raise HTTPException(status_code=502, detail=f"Gemini rejected the chat request format: {provider_message or 'invalid request'}.") from exc
        if status_code == 429:
            raise HTTPException(status_code=503, detail="Gemini rate limit or quota reached. Try again later.") from exc
        raise HTTPException(status_code=502, detail=f"Gemini upstream request failed (HTTP {status_code}, {provider_status or 'provider error'}). Check backend logs for the provider message.") from exc
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(status_code=502, detail="Unable to retrieve a valid Gemini chat response.") from exc

    candidates = data.get("candidates") or []
    parts = (candidates[0].get("content") or {}).get("parts") or [] if candidates else []
    answer = "\n".join(part.get("text", "") for part in parts if isinstance(part, dict)).strip()
    if not answer:
        raise HTTPException(status_code=502, detail="Gemini returned no chat response.")

    return {
        "symbol": symbol,
        "provider": market["provider"],
        "model": model,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "market_data_as_of": market["data_as_of_utc"],
        "news_fetched_at": news_context.get("fetched_at"),
        "news_available": bool(news_context.get("items")),
        "answer": answer,
        "disclaimer": "Market information and AI summaries may be incomplete or delayed. Verify original reporting and provider data. Research only; not investment advice.",
    }
