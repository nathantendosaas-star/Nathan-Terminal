"""Gemini-powered market research endpoint. The API key remains server-side."""
import json
import logging
import os
from pathlib import Path
from typing import Literal

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.market_data.binance import get_binance_candles
from app.market_data.twelve_data import get_twelve_data_candles
from app.market_data.technical import calculate_technical_analysis
from app.analysis.kronos_tokenizer import reconstruct_forecast_candles, tokenize_candles
from app.news.router import get_news
from app.auth.router import get_setting, set_setting

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/analysis", tags=["AI analysis"])
GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/models"
GEMINI_MODELS = ("gemini-3.6-flash", "gemini-3.5-flash-lite")
DEFAULT_GEMINI_MODEL = "gemini-3.6-flash"
_PLAYBOOK_PATH = Path(__file__).resolve().with_name("kronos_playbook.md")
_PLAYBOOK_TEXT = _PLAYBOOK_PATH.read_text(encoding="utf-8") if _PLAYBOOK_PATH.exists() else ""

_FORECAST_SCHEMA = {
    "type": "object",
    "properties": {
        "regime": {"type": "string"},
        "up_probability": {"type": "number"},
        "invalidation_atr": {"type": "number"},
        "news_impact": {"type": "string"},
        "analysis": {"type": "string"},
        "steps": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "step": {"type": "integer"},
                    "delta_close_atr": {"type": "number"},
                    "range_atr": {"type": "number"},
                    "upper_wick_ratio": {"type": "number"},
                    "lower_wick_ratio": {"type": "number"},
                    "p10_close_atr": {"type": "number"},
                    "p90_close_atr": {"type": "number"},
                },
                "required": ["step", "delta_close_atr", "range_atr", "upper_wick_ratio", "lower_wick_ratio", "p10_close_atr", "p90_close_atr"],
            },
        },
    },
    "required": ["regime", "up_probability", "invalidation_atr", "news_impact", "analysis", "steps"],
}


def get_ai_analyst_model() -> str:
    selected = get_setting("gemini_ai_analyst_model", DEFAULT_GEMINI_MODEL).strip()
    return selected if selected in GEMINI_MODELS else DEFAULT_GEMINI_MODEL


def get_active_model() -> str:
    """Backward-compatible alias; General Agent has its own model setting."""
    return get_ai_analyst_model()


class ModelSelection(BaseModel):
    model: Literal["gemini-3.6-flash", "gemini-3.5-flash-lite"]


class AnalysisRequest(BaseModel):
    symbol: str = Field(min_length=1, max_length=30)
    interval: str = Field(default="1h", min_length=2, max_length=4)
    provider: Literal["binance", "twelvedata"] = "binance"
    question: str = Field(default="Forecast the next 10 candles using Kronos K-line structure, volatility regime, and news catalysts.", max_length=1200)
    horizon: int = Field(default=10, ge=3, le=20)
    model: Literal["gemini-3.6-flash", "gemini-3.5-flash-lite"] | None = None


def build_analysis_prompt(symbol: str, interval: str, candles: list[dict], technical: dict, question: str, tokenized: dict | None = None, news: list[dict] | None = None, horizon: int = 10) -> str:
    tok = tokenized or tokenize_candles(candles, technical, lookback=60)
    headlines = news or []
    return "\n\n".join([
        "Never issue personalized investment advice, guaranteed predictions, position sizing, or direct buy/sell instructions. State that this is research, not advice.",
        f"Instrument: {symbol} | Timeframe: {interval} | Forecast Horizon: {horizon} candles",
        f"Last Close: {tok['last_close']} | Last Time (UTC): {tok['last_time']} | ATR(14): {tok['atr_14']} ({tok['atr_pct']}%)",
        f"Technical Context: {json.dumps(tok['indicators'])}",
        f"Pre-Tokenized K-Line Sequence ({tok['lookback_count']} bars, oldest -> latest):",
        "\n".join(tok["compact_sequence"]),
        f"Latest RSS News Headlines ({len(headlines)}): {json.dumps(headlines) if headlines else 'None available.'}",
        f"User question: {question}",
        f"Generate the {horizon}-step Kronos-style forecast in normalized ATR space.",
    ])


@router.get("/status")
async def analysis_status() -> dict:
    return {"provider": "Google Gemini API", "configured": bool(os.getenv("GEMINI_API_KEY", "").strip()), "model": get_ai_analyst_model(), "ai_analyst_model": get_ai_analyst_model(), "models": list(GEMINI_MODELS)}


@router.put("/model")
async def select_gemini_model(selection: ModelSelection) -> dict:
    if not os.getenv("GEMINI_API_KEY", "").strip():
        raise HTTPException(status_code=503, detail="Gemini is not configured. Set GEMINI_API_KEY on the backend.")
    set_setting("gemini_ai_analyst_model", selection.model)
    return {"model": selection.model, "saved": True}


@router.post("")
async def analyze_market(request: AnalysisRequest) -> dict:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise HTTPException(status_code=503, detail="Gemini is not configured. Set GEMINI_API_KEY on the backend.")
    if request.provider == "twelvedata":
        candles = await get_twelve_data_candles(request.symbol, interval=request.interval, limit=100)
        source = "twelve_data"
        symbol = request.symbol.strip().upper()
    else:
        candles = await get_binance_candles(request.symbol, interval=request.interval, limit=120)
        source = "binance_spot"
        symbol = request.symbol.upper().replace("/", "").replace("-", "")

    technical = calculate_technical_analysis(candles)
    tokenized = tokenize_candles(candles, technical, lookback=60)

    news_items: list[dict] = []
    try:
        news_resp = await get_news(symbol=symbol, category="all", q=None, limit=6)
        news_items = [
            {
                "title": item.get("title"),
                "source": item.get("source"),
                "published_at": item.get("published_at"),
                "category": item.get("event_category"),
            }
            for item in (news_resp.get("items") or [])[:6]
        ]
    except Exception:
        news_items = []

    prompt = build_analysis_prompt(symbol, request.interval, candles, technical, request.question.strip(), tokenized=tokenized, news=news_items, horizon=request.horizon)
    model = request.model or get_active_model()
    url = f"{GEMINI_BASE_URL}/{model}:generateContent"
    payload: dict = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {
            "maxOutputTokens": 2200,
            "temperature": 0.35,
            "responseMimeType": "application/json",
            "responseSchema": _FORECAST_SCHEMA,
        },
    }
    if _PLAYBOOK_TEXT:
        payload["systemInstruction"] = {"parts": [{"text": _PLAYBOOK_TEXT}]}

    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(35.0, connect=5.0)) as client:
            response = await client.post(url, headers={"x-goog-api-key": api_key}, json=payload)
            response.raise_for_status()
            data = response.json()
    except httpx.TimeoutException as exc:
        raise HTTPException(status_code=504, detail="Gemini analysis timed out. Try again.") from exc
    except httpx.HTTPStatusError as exc:
        status_code = exc.response.status_code
        try:
            provider_error = exc.response.json().get("error", {})
            provider_status = str(provider_error.get("status", ""))
            provider_message = str(provider_error.get("message", ""))[:500]
        except (ValueError, AttributeError):
            provider_status, provider_message = "", ""
        logger.error(
            "Gemini chart analysis failed: model=%s http_status=%s provider_status=%s message=%s",
            model, status_code, provider_status, provider_message,
        )
        if status_code in (401, 403):
            raise HTTPException(status_code=502, detail="Gemini rejected the configured API key or this project is not allowed to use the model. Check the key's project and Gemini API access.") from exc
        if status_code == 404:
            raise HTTPException(status_code=502, detail=f"Gemini model '{model}' was not found or is not enabled for generateContent on this API key.") from exc
        if status_code == 400:
            raise HTTPException(status_code=502, detail=f"Gemini rejected the analysis request format: {provider_message or 'invalid request'}.") from exc
        if status_code == 429:
            raise HTTPException(status_code=503, detail="Gemini rate limit or quota reached. Try again later.") from exc
        raise HTTPException(status_code=502, detail=f"Gemini upstream request failed (HTTP {status_code}, {provider_status or 'provider error'}). Check backend logs for the provider message.") from exc
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(status_code=502, detail="Unable to retrieve a valid Gemini response.") from exc

    candidates = data.get("candidates") or []
    parts = (candidates[0].get("content") or {}).get("parts") or [] if candidates else []
    raw_text = "\n".join(part.get("text", "") for part in parts if isinstance(part, dict)).strip()
    if not raw_text:
        raise HTTPException(status_code=502, detail="Gemini returned no analysis text.")

    try:
        parsed = json.loads(raw_text)
    except ValueError as exc:
        raise HTTPException(status_code=502, detail="Gemini returned invalid JSON for the K-line forecast.") from exc

    reconstructed = reconstruct_forecast_candles(parsed.get("steps") or [], tokenized, request.interval, request.horizon)
    inv_atr = parsed.get("invalidation_atr")
    invalidation_price = round(tokenized["last_close"] + float(inv_atr) * tokenized["atr_14"], 6) if inv_atr is not None else None

    return {
        "symbol": symbol,
        "interval": request.interval,
        "source": source,
        "model": model,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "candles_analyzed": len(candles),
        "technical_analysis": technical,
        "analysis": parsed.get("analysis") or "",
        "observed_tail": candles[-40:],
        "forecast": {
            "tokenizer_version": tokenized["version"],
            "horizon": len(reconstructed["candles"]),
            "regime": parsed.get("regime") or "UNKNOWN",
            "up_probability": min(1.0, max(0.0, float(parsed.get("up_probability") or 0.5))),
            "expected_return_pct": reconstructed["expected_return_pct"],
            "invalidation_price": invalidation_price,
            "news_impact": parsed.get("news_impact") or "No material news catalyst.",
            "news_count": len(news_items),
            "validation_status": reconstructed["validation_status"],
            "candles": reconstructed["candles"],
        },
        "disclaimer": "Kronos-style AI forecast and research only. Not investment advice or a guaranteed price prediction.",
    }
