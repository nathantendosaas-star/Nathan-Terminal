from datetime import datetime, timezone
import asyncio
import os
from typing import Literal

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from app.market_data.binance import get_binance_candles
from app.market_data.twelve_data import get_twelve_data_candles
from app.market_data.technical import calculate_technical_analysis
from app.market_data.cache import cache_is_fresh, ensure_cache_schema, prefetch_limit, read_cache, refresh_fetch_limit, write_cache
from app.analysis.router import router as analysis_router
from app.analysis.chat_router import router as analysis_chat_router
from app.trading.router import router as trading_router
from app.monitoring.router import router as monitoring_router
from app.news.router import router as news_router
from app.thesis.router import router as thesis_router
from app.sessions.router import router as sessions_router
from app.auth.router import router as auth_router, token_is_valid, auth_is_configured
from app.push.router import router as push_router
from app.database import connect as database_connect

app = FastAPI(title="Nathan Terminal API", version="0.4.0", description="Personal market intelligence and decision-support API.")
app.include_router(analysis_router)
app.include_router(analysis_chat_router)
app.include_router(trading_router)
app.include_router(monitoring_router)
app.include_router(news_router)
app.include_router(thesis_router)
app.include_router(sessions_router)
app.include_router(auth_router)
app.include_router(push_router)

@app.on_event("startup")
async def initialize_postgresql_storage():
    # Create/upgrade the application's private schema before serving requests.
    from app.trading.router import _connect as trading_connect
    from app.monitoring.router import _connect as monitoring_connect
    from app.sessions.router import _connect as sessions_connect
    from app.thesis.router import _connect as thesis_connect
    from app.push.service import _connect as push_connect
    from app.auth.router import _connect as auth_connect
    def initialize_connection(initializer):
        with initializer():
            pass

    # These initializers share tables and foreign-key dependencies. Keep database
    # DDL ordered; parallel CREATE TABLE calls can race inside PostgreSQL.
    await asyncio.to_thread(ensure_cache_schema)
    for initializer in (trading_connect, sessions_connect, thesis_connect, push_connect, auth_connect):
        await asyncio.to_thread(initialize_connection, initializer)
    await asyncio.to_thread(initialize_connection, monitoring_connect)

# Comma-separated origins support separate frontend domains in production.
# Same-origin deployments through the included Nginx proxy do not need CORS.
frontend_origins = [
    origin.strip().rstrip("/")
    for origin in os.getenv("FRONTEND_ORIGIN", "http://localhost:5173").split(",")
    if origin.strip()
]
@app.middleware("http")
async def password_guard(request: Request, call_next):
    path = request.url.path
    if path.startswith("/api/") and path not in {"/api/v1/auth/status", "/api/v1/auth/login"} and request.method != "OPTIONS":
        if auth_is_configured():
            authorization = request.headers.get("authorization", "")
            token = authorization.removeprefix("Bearer ").strip() if authorization.startswith("Bearer ") else ""
            if not token or not token_is_valid(token):
                return JSONResponse(status_code=401, content={"detail": "Authentication required. Unlock your terminal and try again."})
    return await call_next(request)


app.add_middleware(
    CORSMiddleware,
    allow_origins=frontend_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization"],
)


class ServiceStatus(BaseModel):
    status: str
    service: str
    version: str
    timestamp: datetime
    market_data: str


@app.get("/health", response_model=ServiceStatus)
async def health() -> ServiceStatus:
    return ServiceStatus(status="ok", service="nathan-terminal-api", version=app.version, timestamp=datetime.now(timezone.utc), market_data="binance_and_twelve_data")




@app.get("/ready")
async def readiness() -> dict[str, str]:
    """Confirm the API process can reach PostgreSQL before activating a session."""
    try:
        with database_connect() as conn:
            conn.execute("SELECT 1").fetchone()
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Database is not ready.") from exc
    return {"status": "ready", "database": "connected"}

@app.get("/api/v1/overview")
async def overview() -> dict[str, str]:
    return {
        "mode": "research_only",
        "market_data": "binance_and_twelve_data",
        "ai_analyst": "gemini_optional",
        "trade_desk": "manual_only",
        "session_max_duration_hours": "8",
        "message": "Market data, on-demand Gemini research, and a manual-only trade desk are available; no broker execution is enabled.",
    }


@app.get("/api/v1/markets/{symbol:path}/candles")
async def market_candles(
    symbol: str,
    interval: str = Query(default="1h"),
    limit: int = Query(default=100, ge=1, le=500),
    provider: Literal["binance", "twelvedata"] = Query(default="binance"),
) -> dict:
    normalized_symbol = symbol.strip().upper() if provider == "twelvedata" else symbol.upper().replace("/", "").replace("-", "")
    source = "twelve_data" if provider == "twelvedata" else "binance_spot"
    cached, fetched_at = read_cache(provider, normalized_symbol, interval)
    fresh = cache_is_fresh(fetched_at)
    is_live = True
    cache_status = "HIT" if fresh and len(cached) >= limit else "MISS"
    if fresh and len(cached) >= limit:
        all_candles = cached
    else:
        fetch_limit = refresh_fetch_limit(interval, limit, provider, cached)
        try:
            if provider == "twelvedata":
                incoming = await get_twelve_data_candles(symbol, interval=interval, limit=fetch_limit)
            else:
                incoming = await get_binance_candles(symbol, interval=interval, limit=fetch_limit)
            all_candles = write_cache(provider, normalized_symbol, interval, incoming)
            cache_status = "REFRESHED"
        except HTTPException:
            if not cached:
                raise
            all_candles = cached
            is_live = False
            cache_status = "STALE_FALLBACK"
    candles = all_candles[-limit:]
    return {
        "symbol": normalized_symbol,
        "interval": interval,
        "source": source,
        "is_live": is_live,
        "cache_status": cache_status,
        "cached_candle_count": len(all_candles),
        "count": len(candles),
        "candles": candles,
        "technical_analysis": calculate_technical_analysis(candles),
    }
