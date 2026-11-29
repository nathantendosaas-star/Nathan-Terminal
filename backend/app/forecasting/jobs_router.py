"""Authenticated REST API for durable sequential LLM forecast jobs."""
from __future__ import annotations

import asyncio
import hashlib
import os
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from app.auth.router import auth_is_configured, token_is_valid
from app.forecasting.gemini_forecaster import ALLOWED_MODELS, GeminiForecaster
from app.forecasting.market_context import MarketContextEncoder
from app.forecasting.market_data_validation import CanonicalCandle, parse_utc
from app.forecasting.repository import ForecastJobRecord, ForecastJobRepository, ForecastStepRecord
from app.forecasting.safeguards import (
    compute_forecast_monitoring,
    is_kill_switch_active,
    is_llm_forecast_enabled,
    set_db_kill_switch,
)
from app.forecasting.sequential_runner import (
    ForecastJobLimitError,
    ForecastLimits,
    SequentialForecastRunner,
    timeframe_timedelta,
)
from app.market_data.binance import get_binance_candles
from app.market_data.twelve_data import get_twelve_data_candles

router = APIRouter(prefix="/api/v1/forecasts/llm", tags=["llm-forecasts"])

ALLOWLISTED_SYMBOLS = frozenset({"BTCUSDT", "ETHUSDT", "SOLUSDT", "NVDA", "AAPL", "GOOGL"})
ALLOWLISTED_PROVIDERS = frozenset({"binance", "twelvedata"})
ALLOWLISTED_TIMEFRAMES = frozenset({"15m", "1h", "4h", "1d"})

_BACKGROUND_TASKS: set[asyncio.Task[Any]] = set()


class KillSwitchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    active: bool


class CreateLlmForecastJobRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    symbol: str = Field(min_length=1, max_length=24)
    provider: str = Field(default="binance", min_length=1, max_length=20)
    timeframe: str = Field(default="1h", min_length=2, max_length=8)
    horizon: int = Field(default=3, ge=1, le=12)
    lookback: int = Field(default=128, ge=32, le=256)
    idempotency_key: str = Field(min_length=8, max_length=128)


def _get_owner_id(request: Request) -> str:
    authorization = request.headers.get("authorization", "")
    token = authorization.removeprefix("Bearer ").strip() if authorization.startswith("Bearer ") else ""
    if auth_is_configured():
        if not token or not token_is_valid(token):
            raise HTTPException(status_code=401, detail="Authentication required.")
        return "owner_" + hashlib.sha256(token.encode("utf-8")).hexdigest()[:24]
    if token:
        return "owner_" + hashlib.sha256(token.encode("utf-8")).hexdigest()[:24]
    return "local_owner"


def _get_repository() -> ForecastJobRepository:
    return ForecastJobRepository()


def _get_forecaster() -> GeminiForecaster:
    return GeminiForecaster()


def _get_runner(
    repo: ForecastJobRepository = Depends(_get_repository),
    forecaster: GeminiForecaster = Depends(_get_forecaster),
) -> SequentialForecastRunner:
    return SequentialForecastRunner(repository=repo, forecaster=forecaster)


def _job_to_dict(job: ForecastJobRecord) -> dict[str, Any]:
    return {
        "job_id": job.id,
        "status": job.status,
        "symbol": job.symbol,
        "provider": job.provider,
        "timeframe": job.timeframe,
        "forecast_origin": job.forecast_origin,
        "horizon": job.horizon,
        "completed_steps": job.completed_steps,
        "model_alias": job.model_alias,
        "model_version": job.model_version,
        "prompt_version": job.prompt_version,
        "schema_version": job.schema_version,
        "feature_version": job.feature_version,
        "snapshot_hash": job.snapshot_hash,
        "retry_count": job.retry_count,
        "total_tokens": job.total_tokens,
        "estimated_cost_usd": job.estimated_cost_usd,
        "error_code": job.error_code,
        "terminal_reason": job.terminal_reason,
        "cancel_requested": job.cancel_requested,
        "expires_at": job.expires_at,
        "created_at": job.created_at,
        "started_at": job.started_at,
        "updated_at": job.updated_at,
        "completed_at": job.completed_at,
        "experimental": True,
    }


def _step_to_dict(step: ForecastStepRecord) -> dict[str, Any]:
    return {
        "status": "PREDICTED",
        "step_index": step.step_index,
        "time": step.target_timestamp,
        "open": step.open,
        "high": step.high,
        "low": step.low,
        "close": step.close,
        "volume": step.volume,
        "scenario_note": step.scenario_note,
        "validation_status": step.validation_status,
        "latency_ms": step.latency_ms,
    }


def _normalize_raw_candles(
    raw_candles: list[dict[str, Any]],
    *,
    symbol: str,
    provider: str,
    timeframe: str,
    now: datetime,
) -> list[CanonicalCandle]:
    delta = timeframe_timedelta(timeframe)
    normalized: list[CanonicalCandle] = []
    for item in raw_candles:
        start = parse_utc(item["time"])
        end = parse_utc(item["close_time"]) if item.get("close_time") else start + delta
        is_closed = end <= now
        if not is_closed:
            continue
        normalized.append(
            CanonicalCandle(
                symbol=symbol,
                provider=provider,
                timeframe=timeframe,
                interval_start=start,
                interval_end=end,
                open=float(item["open"]),
                high=float(item["high"]),
                low=float(item["low"]),
                close=float(item["close"]),
                volume=float(item["volume"]) if item.get("volume") is not None else None,
                is_closed=True,
                source_timestamp=end,
                received_at=now,
            )
        )
    return normalized


async def _fetch_candles(symbol: str, provider: str, timeframe: str, limit: int) -> list[dict[str, Any]]:
    if provider == "twelvedata":
        payload = await get_twelve_data_candles(symbol, interval=timeframe, limit=limit)
    else:
        payload = await get_binance_candles(symbol, interval=timeframe, limit=limit)
    # Both provider adapters already return normalized candle lists.
    return list(payload or [])


async def _schedule_runner(runner: SequentialForecastRunner, job_id: str) -> None:
    # FastAPI awaits async background callbacks on the request's event loop.
    task = asyncio.create_task(runner.run_job(job_id))
    _BACKGROUND_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_TASKS.discard)


@router.get("/status")
async def llm_forecast_status(
    _owner_id: str = Depends(_get_owner_id),
    repo: ForecastJobRepository = Depends(_get_repository),
) -> dict[str, Any]:
    enabled = is_llm_forecast_enabled(repo)
    kill_switch = is_kill_switch_active(repo)
    model = os.getenv("FORECAST_GEMINI_MODEL", "gemini-3.8-flash").strip()
    limits = ForecastLimits.from_env()
    return {
        "enabled": enabled,
        "kill_switch_active": kill_switch,
        "engine": "gemini_sequential",
        "experimental": True,
        "model": model if model in ALLOWED_MODELS else ALLOWED_MODELS[0],
        "allowed_symbols": sorted(ALLOWLISTED_SYMBOLS),
        "allowed_providers": sorted(ALLOWLISTED_PROVIDERS),
        "allowed_timeframes": sorted(ALLOWLISTED_TIMEFRAMES),
        "limits": {
            "max_horizon": limits.max_horizon,
            "max_concurrent_jobs": limits.max_concurrent_jobs,
            "job_ttl_seconds": limits.job_ttl_seconds,
        },
    }


@router.post("/jobs")
async def create_llm_forecast_job(
    payload: CreateLlmForecastJobRequest,
    background_tasks: BackgroundTasks,
    owner_id: str = Depends(_get_owner_id),
    repo: ForecastJobRepository = Depends(_get_repository),
    runner: SequentialForecastRunner = Depends(_get_runner),
) -> dict[str, Any]:
    if not is_llm_forecast_enabled(repo):
        raise HTTPException(status_code=503, detail="Experimental LLM forecasting is disabled.")

    symbol = payload.symbol.strip().upper()
    provider = payload.provider.strip().lower()
    timeframe = payload.timeframe.strip()
    if symbol not in ALLOWLISTED_SYMBOLS:
        raise HTTPException(status_code=422, detail="Symbol is not allowlisted for LLM forecasting.")
    provider_symbols = {
        "binance": {"BTCUSDT", "ETHUSDT", "SOLUSDT"},
        "twelvedata": {"NVDA", "AAPL", "GOOGL"},
    }
    if provider in provider_symbols and symbol not in provider_symbols[provider]:
        raise HTTPException(status_code=422, detail="Symbol is not supported by the selected market-data provider.")
    if provider not in ALLOWLISTED_PROVIDERS:
        raise HTTPException(status_code=422, detail="Provider is not allowlisted for LLM forecasting.")
    if timeframe not in ALLOWLISTED_TIMEFRAMES:
        raise HTTPException(status_code=422, detail="Timeframe is not allowlisted for LLM forecasting.")

    try:
        raw_candles = await _fetch_candles(symbol, provider, timeframe, payload.lookback + 2)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=502, detail="Unable to load market candles for forecast.") from exc

    now = datetime.now(timezone.utc)
    canonical = _normalize_raw_candles(raw_candles, symbol=symbol, provider=provider, timeframe=timeframe, now=now)
    if not canonical:
        raise HTTPException(status_code=422, detail="No closed market candles available for forecast.")

    try:
        context = MarketContextEncoder(lookback=payload.lookback).encode(canonical)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    try:
        job, created = runner.create_job(
            owner_id=owner_id,
            idempotency_key=payload.idempotency_key,
            context=context,
            horizon=payload.horizon,
        )
    except ForecastJobLimitError as exc:
        status_code = 429 if exc.code in {"CONCURRENCY_LIMIT_EXCEEDED", "DAILY_BUDGET_EXCEEDED"} else 422
        raise HTTPException(status_code=status_code, detail=str(exc)) from exc

    if created and job.status == "QUEUED":
        background_tasks.add_task(_schedule_runner, runner, job.id)

    return {"created": created, "job": _job_to_dict(job)}


@router.get("/jobs/latest")
async def get_latest_llm_forecast_job(
    owner_id: str = Depends(_get_owner_id),
    repo: ForecastJobRepository = Depends(_get_repository),
) -> dict[str, Any]:
    job = repo.get_latest_job_for_owner(owner_id)
    if job is None:
        return {"job": None}
    return {"job": _job_to_dict(job)}


@router.get("/jobs/{job_id}")
async def get_llm_forecast_job(
    job_id: str,
    owner_id: str = Depends(_get_owner_id),
    repo: ForecastJobRepository = Depends(_get_repository),
) -> dict[str, Any]:
    job = repo.get_job(job_id, owner_id=owner_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Forecast job not found.")
    return {"job": _job_to_dict(job)}


@router.get("/jobs/{job_id}/result")
async def get_llm_forecast_job_result(
    job_id: str,
    owner_id: str = Depends(_get_owner_id),
    repo: ForecastJobRepository = Depends(_get_repository),
) -> dict[str, Any]:
    job = repo.get_job(job_id, owner_id=owner_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Forecast job not found.")
    steps = repo.list_steps(job_id)
    return {
        "job": _job_to_dict(job),
        "predicted_candles": [_step_to_dict(step) for step in steps],
        "experimental": True,
        "disclaimer": "Experimental sequential LLM forecast. Not guaranteed and never modifies historical data or risk checks.",
    }


@router.post("/jobs/{job_id}/cancel")
async def cancel_llm_forecast_job(
    job_id: str,
    owner_id: str = Depends(_get_owner_id),
    runner: SequentialForecastRunner = Depends(_get_runner),
) -> dict[str, Any]:
    job = runner.cancel_job(job_id, owner_id=owner_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Forecast job not found.")
    return {"job": _job_to_dict(job)}


@router.get("/monitoring")
async def get_llm_forecast_monitoring(
    _owner_id: str = Depends(_get_owner_id),
    repo: ForecastJobRepository = Depends(_get_repository),
) -> dict[str, Any]:
    return compute_forecast_monitoring(repo)


@router.post("/kill-switch")
async def set_llm_forecast_kill_switch(
    payload: KillSwitchRequest,
    _owner_id: str = Depends(_get_owner_id),
    repo: ForecastJobRepository = Depends(_get_repository),
) -> dict[str, Any]:
    set_db_kill_switch(repo, active=payload.active)
    return {
        "kill_switch_active": is_kill_switch_active(repo),
        "enabled": is_llm_forecast_enabled(repo),
    }
