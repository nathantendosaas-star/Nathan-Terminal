"""Durable PostgreSQL repository for sequential LLM forecast jobs and steps.

All database transactions are kept short and strictly outside provider network
calls. Predicted steps are stored separately from observed market candles.
"""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from app.database import Connection, connect as _postgres_connect
from app.forecasting.forecast_validator import PredictedCandle
from app.forecasting.market_context import MarketContext

TERMINAL_JOB_STATUSES = frozenset({"SUCCEEDED", "PARTIAL", "FAILED", "CANCELLED", "EXPIRED"})
ACTIVE_JOB_STATUSES = frozenset({"QUEUED", "RUNNING"})


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc).isoformat()
    return dt.astimezone(timezone.utc).isoformat()


def _parse_iso(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


@dataclass(frozen=True)
class ForecastJobRecord:
    id: str
    owner_id: str
    idempotency_key: str
    input_id: str
    snapshot_hash: str
    symbol: str
    provider: str
    timeframe: str
    forecast_origin: str
    horizon: int
    completed_steps: int
    status: str
    model_alias: str
    model_version: str
    prompt_version: str
    schema_version: str
    feature_version: str
    retry_count: int
    total_prompt_tokens: int
    total_output_tokens: int
    total_thinking_tokens: int
    total_tokens: int
    estimated_cost_usd: float
    error_code: str | None
    terminal_reason: str | None
    lease_owner: str | None
    lease_expires_at: str | None
    heartbeat_at: str | None
    cancel_requested: bool
    expires_at: str
    created_at: str
    started_at: str | None
    updated_at: str
    completed_at: str | None


@dataclass(frozen=True)
class ForecastStepRecord:
    job_id: str
    step_index: int
    target_timestamp: str
    open: float
    high: float
    low: float
    close: float
    volume: float | None
    scenario_note: str | None
    model_alias: str
    model_version: str
    prompt_version: str
    schema_version: str
    validation_status: str
    latency_ms: int
    request_id: str | None
    prompt_tokens: int | None
    output_tokens: int | None
    thinking_tokens: int | None
    total_tokens: int | None
    estimated_cost_usd: float
    created_at: str


def _row_to_job(row: dict[str, Any]) -> ForecastJobRecord:
    return ForecastJobRecord(
        id=row["id"],
        owner_id=row["owner_id"],
        idempotency_key=row["idempotency_key"],
        input_id=row["input_id"],
        snapshot_hash=row["snapshot_hash"],
        symbol=row["symbol"],
        provider=row["provider"],
        timeframe=row["timeframe"],
        forecast_origin=row["forecast_origin"],
        horizon=int(row["horizon"]),
        completed_steps=int(row["completed_steps"]),
        status=row["status"],
        model_alias=row["model_alias"],
        model_version=row["model_version"],
        prompt_version=row["prompt_version"],
        schema_version=row["schema_version"],
        feature_version=row["feature_version"],
        retry_count=int(row["retry_count"]),
        total_prompt_tokens=int(row["total_prompt_tokens"]),
        total_output_tokens=int(row["total_output_tokens"]),
        total_thinking_tokens=int(row["total_thinking_tokens"]),
        total_tokens=int(row["total_tokens"]),
        estimated_cost_usd=float(row["estimated_cost_usd"]),
        error_code=row.get("error_code"),
        terminal_reason=row.get("terminal_reason"),
        lease_owner=row.get("lease_owner"),
        lease_expires_at=row.get("lease_expires_at"),
        heartbeat_at=row.get("heartbeat_at"),
        cancel_requested=bool(row.get("cancel_requested", 0)),
        expires_at=row["expires_at"],
        created_at=row["created_at"],
        started_at=row.get("started_at"),
        updated_at=row["updated_at"],
        completed_at=row.get("completed_at"),
    )


def _row_to_step(row: dict[str, Any]) -> ForecastStepRecord:
    return ForecastStepRecord(
        job_id=row["job_id"],
        step_index=int(row["step_index"]),
        target_timestamp=row["target_timestamp"],
        open=float(row["open"]),
        high=float(row["high"]),
        low=float(row["low"]),
        close=float(row["close"]),
        volume=float(row["volume"]) if row.get("volume") is not None else None,
        scenario_note=row.get("scenario_note"),
        model_alias=row["model_alias"],
        model_version=row["model_version"],
        prompt_version=row["prompt_version"],
        schema_version=row["schema_version"],
        validation_status=row["validation_status"],
        latency_ms=int(row["latency_ms"]),
        request_id=row.get("request_id"),
        prompt_tokens=int(row["prompt_tokens"]) if row.get("prompt_tokens") is not None else None,
        output_tokens=int(row["output_tokens"]) if row.get("output_tokens") is not None else None,
        thinking_tokens=int(row["thinking_tokens"]) if row.get("thinking_tokens") is not None else None,
        total_tokens=int(row["total_tokens"]) if row.get("total_tokens") is not None else None,
        estimated_cost_usd=float(row.get("estimated_cost_usd") or 0.0),
        created_at=row["created_at"],
    )


class ForecastJobRepository:
    """Transactional persistence for forecast inputs, jobs, steps, and attempts."""

    def __init__(self, connect_fn: Callable[[], Connection] | None = None):
        self._connect_fn = connect_fn or _postgres_connect
        self._schema_initialized = False

    def _connect(self) -> Connection:
        conn = self._connect_fn()
        if not self._schema_initialized:
            self._ensure_schema(conn)
            self._schema_initialized = True
        return conn

    @staticmethod
    def _ensure_schema(conn: Connection) -> None:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS llm_forecast_inputs (
              id TEXT PRIMARY KEY,
              snapshot_hash TEXT NOT NULL,
              symbol TEXT NOT NULL,
              provider TEXT NOT NULL,
              timeframe TEXT NOT NULL,
              forecast_origin TEXT NOT NULL,
              schema_version TEXT NOT NULL,
              feature_version TEXT NOT NULL,
              context_json TEXT NOT NULL,
              created_at TEXT NOT NULL,
              UNIQUE (snapshot_hash, schema_version, feature_version)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS llm_forecast_jobs (
              id TEXT PRIMARY KEY,
              owner_id TEXT NOT NULL,
              idempotency_key TEXT NOT NULL,
              input_id TEXT NOT NULL REFERENCES llm_forecast_inputs(id),
              snapshot_hash TEXT NOT NULL,
              symbol TEXT NOT NULL,
              provider TEXT NOT NULL,
              timeframe TEXT NOT NULL,
              forecast_origin TEXT NOT NULL,
              horizon INTEGER NOT NULL,
              completed_steps INTEGER NOT NULL DEFAULT 0,
              status TEXT NOT NULL CHECK (status IN ('QUEUED','RUNNING','SUCCEEDED','PARTIAL','FAILED','CANCELLED','EXPIRED')),
              model_alias TEXT NOT NULL,
              model_version TEXT NOT NULL,
              prompt_version TEXT NOT NULL,
              schema_version TEXT NOT NULL,
              feature_version TEXT NOT NULL,
              retry_count INTEGER NOT NULL DEFAULT 0,
              total_prompt_tokens INTEGER NOT NULL DEFAULT 0,
              total_output_tokens INTEGER NOT NULL DEFAULT 0,
              total_thinking_tokens INTEGER NOT NULL DEFAULT 0,
              total_tokens INTEGER NOT NULL DEFAULT 0,
              estimated_cost_usd DOUBLE PRECISION NOT NULL DEFAULT 0,
              error_code TEXT,
              terminal_reason TEXT,
              lease_owner TEXT,
              lease_expires_at TEXT,
              heartbeat_at TEXT,
              cancel_requested INTEGER NOT NULL DEFAULT 0,
              expires_at TEXT NOT NULL,
              created_at TEXT NOT NULL,
              started_at TEXT,
              updated_at TEXT NOT NULL,
              completed_at TEXT,
              UNIQUE (owner_id, idempotency_key)
            )
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_llm_forecast_jobs_owner_created
              ON llm_forecast_jobs (owner_id, created_at DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_llm_forecast_jobs_status_lease
              ON llm_forecast_jobs (status, lease_expires_at)
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS llm_forecast_steps (
              id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
              job_id TEXT NOT NULL REFERENCES llm_forecast_jobs(id),
              step_index INTEGER NOT NULL,
              target_timestamp TEXT NOT NULL,
              open DOUBLE PRECISION NOT NULL,
              high DOUBLE PRECISION NOT NULL,
              low DOUBLE PRECISION NOT NULL,
              close DOUBLE PRECISION NOT NULL,
              volume DOUBLE PRECISION,
              scenario_note TEXT,
              model_alias TEXT NOT NULL,
              model_version TEXT NOT NULL,
              prompt_version TEXT NOT NULL,
              schema_version TEXT NOT NULL,
              validation_status TEXT NOT NULL,
              latency_ms INTEGER NOT NULL,
              request_id TEXT,
              prompt_tokens INTEGER,
              output_tokens INTEGER,
              thinking_tokens INTEGER,
              total_tokens INTEGER,
              estimated_cost_usd DOUBLE PRECISION NOT NULL DEFAULT 0,
              created_at TEXT NOT NULL,
              UNIQUE (job_id, step_index)
            )
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_llm_forecast_steps_job_step
              ON llm_forecast_steps (job_id, step_index)
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS llm_forecast_step_attempts (
              id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
              job_id TEXT NOT NULL REFERENCES llm_forecast_jobs(id),
              step_index INTEGER NOT NULL,
              attempt_number INTEGER NOT NULL,
              outcome TEXT NOT NULL,
              error_code TEXT,
              request_id TEXT,
              latency_ms INTEGER,
              created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_llm_forecast_step_attempts_job_step
              ON llm_forecast_step_attempts (job_id, step_index)
            """
        )

    def ensure_schema(self) -> None:
        with self._connect():
            pass

    def create_or_get_job(
        self,
        *,
        owner_id: str,
        idempotency_key: str,
        context: MarketContext,
        horizon: int,
        model_alias: str,
        model_version: str,
        prompt_version: str,
        response_schema_version: str,
        ttl_seconds: int,
        now: datetime | None = None,
    ) -> tuple[ForecastJobRecord, bool]:
        """Create a queued job or return the existing idempotent job.

        Returns ``(job, created)``.
        """
        current = now or _utc_now()
        now_iso = _iso(current)
        expires_iso = _iso(current + timedelta(seconds=ttl_seconds))
        context_json = json.dumps(context.model_dump(mode="json"), separators=(",", ":"), sort_keys=True)

        with self._connect() as conn:
            existing = conn.execute(
                "SELECT * FROM llm_forecast_jobs WHERE owner_id = ? AND idempotency_key = ?",
                (owner_id, idempotency_key),
            ).fetchone()
            if existing is not None:
                return _row_to_job(existing), False

            input_row = conn.execute(
                """
                SELECT id FROM llm_forecast_inputs
                WHERE snapshot_hash = ? AND schema_version = ? AND feature_version = ?
                """,
                (context.snapshot_hash, context.schema_version, context.feature_version),
            ).fetchone()
            if input_row is not None:
                input_id = input_row["id"]
            else:
                input_id = f"fci_{uuid.uuid4().hex}"
                conn.execute(
                    """
                    INSERT INTO llm_forecast_inputs (
                      id, snapshot_hash, symbol, provider, timeframe,
                      forecast_origin, schema_version, feature_version, context_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT (snapshot_hash, schema_version, feature_version) DO NOTHING
                    """,
                    (
                        input_id,
                        context.snapshot_hash,
                        context.symbol,
                        context.provider,
                        context.timeframe,
                        context.last_closed_candle_at,
                        context.schema_version,
                        context.feature_version,
                        context_json,
                        now_iso,
                    ),
                )
                refetched = conn.execute(
                    """
                    SELECT id FROM llm_forecast_inputs
                    WHERE snapshot_hash = ? AND schema_version = ? AND feature_version = ?
                    """,
                    (context.snapshot_hash, context.schema_version, context.feature_version),
                ).fetchone()
                input_id = refetched["id"]

            job_id = f"fcj_{uuid.uuid4().hex}"
            conn.execute(
                """
                INSERT INTO llm_forecast_jobs (
                  id, owner_id, idempotency_key, input_id, snapshot_hash,
                  symbol, provider, timeframe, forecast_origin, horizon,
                  completed_steps, status, model_alias, model_version,
                  prompt_version, schema_version, feature_version,
                  expires_at, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 'QUEUED', ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (owner_id, idempotency_key) DO NOTHING
                """,
                (
                    job_id,
                    owner_id,
                    idempotency_key,
                    input_id,
                    context.snapshot_hash,
                    context.symbol,
                    context.provider,
                    context.timeframe,
                    context.last_closed_candle_at,
                    horizon,
                    model_alias,
                    model_version,
                    prompt_version,
                    response_schema_version,
                    context.feature_version,
                    expires_iso,
                    now_iso,
                    now_iso,
                ),
            )
            row = conn.execute(
                "SELECT * FROM llm_forecast_jobs WHERE owner_id = ? AND idempotency_key = ?",
                (owner_id, idempotency_key),
            ).fetchone()
            assert row is not None
            return _row_to_job(row), row["id"] == job_id

    def get_job(self, job_id: str, *, owner_id: str | None = None) -> ForecastJobRecord | None:
        with self._connect() as conn:
            if owner_id is not None:
                row = conn.execute(
                    "SELECT * FROM llm_forecast_jobs WHERE id = ? AND owner_id = ?",
                    (job_id, owner_id),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT * FROM llm_forecast_jobs WHERE id = ?",
                    (job_id,),
                ).fetchone()
        return _row_to_job(row) if row is not None else None

    def get_latest_job_for_owner(self, owner_id: str) -> ForecastJobRecord | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM llm_forecast_jobs WHERE owner_id = ? ORDER BY created_at DESC LIMIT 1",
                (owner_id,),
            ).fetchone()
        return _row_to_job(row) if row is not None else None

    def get_input_context(self, input_id: str) -> MarketContext:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT context_json FROM llm_forecast_inputs WHERE id = ?",
                (input_id,),
            ).fetchone()
        if row is None:
            raise KeyError(f"Forecast input snapshot {input_id} not found.")
        return MarketContext.model_validate(json.loads(row["context_json"]))

    def list_steps(self, job_id: str) -> list[ForecastStepRecord]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM llm_forecast_steps WHERE job_id = ? ORDER BY step_index ASC",
                (job_id,),
            ).fetchall()
        return [_row_to_step(row) for row in rows]

    def count_active_jobs(self, owner_id: str | None = None) -> int:
        with self._connect() as conn:
            if owner_id is not None:
                row = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM llm_forecast_jobs WHERE owner_id = ? AND status IN ('QUEUED', 'RUNNING')",
                    (owner_id,),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM llm_forecast_jobs WHERE status IN ('QUEUED', 'RUNNING')",
                ).fetchone()
        return int(row["cnt"]) if row is not None else 0

    def get_daily_usage(self, *, day_utc: datetime | None = None) -> tuple[int, float]:
        target_day = (day_utc or _utc_now()).astimezone(timezone.utc)
        day_start = target_day.replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
        day_end = (target_day.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)).isoformat()
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT COALESCE(SUM(total_tokens), 0) AS tokens,
                       COALESCE(SUM(estimated_cost_usd), 0) AS cost_usd
                FROM llm_forecast_jobs
                WHERE created_at >= ? AND created_at < ?
                """,
                (day_start, day_end),
            ).fetchone()
        if row is None:
            return 0, 0.0
        return int(row["tokens"]), float(row["cost_usd"])

    def claim_job(
        self,
        job_id: str,
        *,
        worker_id: str,
        lease_seconds: int,
        now: datetime | None = None,
    ) -> ForecastJobRecord | None:
        """Atomically claim a QUEUED or lease-expired RUNNING job for execution."""
        current = now or _utc_now()
        now_iso = _iso(current)
        lease_expires_iso = _iso(current + timedelta(seconds=lease_seconds))

        with self._connect() as conn:
            cur = conn.execute(
                """
                UPDATE llm_forecast_jobs
                SET status = 'RUNNING',
                    lease_owner = ?,
                    lease_expires_at = ?,
                    heartbeat_at = ?,
                    started_at = COALESCE(started_at, ?),
                    updated_at = ?
                WHERE id = ?
                  AND cancel_requested = 0
                  AND expires_at > ?
                  AND (
                    status = 'QUEUED'
                    OR (status = 'RUNNING' AND (lease_expires_at IS NULL OR lease_expires_at <= ?))
                  )
                """,
                (
                    worker_id,
                    lease_expires_iso,
                    now_iso,
                    now_iso,
                    now_iso,
                    job_id,
                    now_iso,
                    now_iso,
                ),
            )
            if cur.rowcount == 0:
                return None
            row = conn.execute(
                "SELECT * FROM llm_forecast_jobs WHERE id = ?",
                (job_id,),
            ).fetchone()
        return _row_to_job(row) if row is not None else None

    def renew_lease(
        self,
        job_id: str,
        *,
        worker_id: str,
        lease_seconds: int,
        now: datetime | None = None,
    ) -> bool:
        current = now or _utc_now()
        now_iso = _iso(current)
        lease_expires_iso = _iso(current + timedelta(seconds=lease_seconds))
        with self._connect() as conn:
            cur = conn.execute(
                """
                UPDATE llm_forecast_jobs
                SET lease_expires_at = ?,
                    heartbeat_at = ?,
                    updated_at = ?
                WHERE id = ? AND status = 'RUNNING' AND lease_owner = ?
                """,
                (lease_expires_iso, now_iso, now_iso, job_id, worker_id),
            )
            return cur.rowcount > 0

    def record_step_attempt(
        self,
        *,
        job_id: str,
        step_index: int,
        attempt_number: int,
        outcome: str,
        error_code: str | None = None,
        request_id: str | None = None,
        latency_ms: int | None = None,
        now: datetime | None = None,
    ) -> None:
        now_iso = _iso(now or _utc_now())
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO llm_forecast_step_attempts (
                  job_id, step_index, attempt_number, outcome,
                  error_code, request_id, latency_ms, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    job_id,
                    step_index,
                    attempt_number,
                    outcome,
                    error_code,
                    request_id,
                    latency_ms,
                    now_iso,
                ),
            )

    def increment_retry_count(self, job_id: str, *, worker_id: str, now: datetime | None = None) -> None:
        now_iso = _iso(now or _utc_now())
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE llm_forecast_jobs
                SET retry_count = retry_count + 1,
                    updated_at = ?
                WHERE id = ? AND lease_owner = ?
                """,
                (now_iso, job_id, worker_id),
            )

    def save_step_and_advance(
        self,
        *,
        job_id: str,
        worker_id: str,
        candle: PredictedCandle,
        latency_ms: int,
        request_id: str | None,
        prompt_tokens: int | None,
        output_tokens: int | None,
        thinking_tokens: int | None,
        total_tokens: int | None,
        estimated_cost_usd: float,
        lease_seconds: int,
        now: datetime | None = None,
    ) -> ForecastJobRecord:
        """Persist one validated step and advance job counters atomically."""
        current = now or _utc_now()
        now_iso = _iso(current)
        lease_expires_iso = _iso(current + timedelta(seconds=lease_seconds))

        with self._connect() as conn:
            job_row = conn.execute(
                "SELECT * FROM llm_forecast_jobs WHERE id = ?",
                (job_id,),
            ).fetchone()
            if job_row is None:
                raise KeyError(f"Forecast job {job_id} not found.")
            if job_row["lease_owner"] != worker_id or job_row["status"] != "RUNNING":
                raise RuntimeError("Worker no longer holds an active lease for this forecast job.")

            conn.execute(
                """
                INSERT INTO llm_forecast_steps (
                  job_id, step_index, target_timestamp, open, high, low, close, volume,
                  scenario_note, model_alias, model_version, prompt_version, schema_version,
                  validation_status, latency_ms, request_id, prompt_tokens, output_tokens,
                  thinking_tokens, total_tokens, estimated_cost_usd, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    job_id,
                    candle.step_index,
                    _iso(candle.target_timestamp),
                    candle.open,
                    candle.high,
                    candle.low,
                    candle.close,
                    candle.volume,
                    candle.scenario_note,
                    candle.model_alias,
                    candle.model_version,
                    candle.prompt_version,
                    candle.schema_version,
                    candle.validation_status,
                    latency_ms,
                    request_id,
                    prompt_tokens,
                    output_tokens,
                    thinking_tokens,
                    total_tokens,
                    estimated_cost_usd,
                    now_iso,
                ),
            )
            conn.execute(
                """
                UPDATE llm_forecast_jobs
                SET completed_steps = ?,
                    total_prompt_tokens = total_prompt_tokens + ?,
                    total_output_tokens = total_output_tokens + ?,
                    total_thinking_tokens = total_thinking_tokens + ?,
                    total_tokens = total_tokens + ?,
                    estimated_cost_usd = estimated_cost_usd + ?,
                    lease_expires_at = ?,
                    heartbeat_at = ?,
                    updated_at = ?
                WHERE id = ? AND lease_owner = ?
                """,
                (
                    candle.step_index,
                    prompt_tokens or 0,
                    output_tokens or 0,
                    thinking_tokens or 0,
                    total_tokens or 0,
                    estimated_cost_usd,
                    lease_expires_iso,
                    now_iso,
                    now_iso,
                    job_id,
                    worker_id,
                ),
            )
            updated = conn.execute(
                "SELECT * FROM llm_forecast_jobs WHERE id = ?",
                (job_id,),
            ).fetchone()
        assert updated is not None
        return _row_to_job(updated)

    def finalize_job(
        self,
        job_id: str,
        *,
        status: str,
        error_code: str | None = None,
        terminal_reason: str | None = None,
        now: datetime | None = None,
        expected_worker_id: str | None = None,
    ) -> ForecastJobRecord:
        if status not in TERMINAL_JOB_STATUSES:
            raise ValueError(f"Invalid terminal job status: {status}")
        now_iso = _iso(now or _utc_now())
        with self._connect() as conn:
            where_clause = "WHERE id = ?"
            params: list[Any] = [status, error_code, terminal_reason, now_iso, now_iso, job_id]
            if expected_worker_id is not None:
                where_clause += " AND status = 'RUNNING' AND lease_owner = ?"
                params.append(expected_worker_id)
            cur = conn.execute(
                f"""
                UPDATE llm_forecast_jobs
                SET status = ?,
                    error_code = ?,
                    terminal_reason = ?,
                    lease_owner = NULL,
                    lease_expires_at = NULL,
                    completed_at = COALESCE(completed_at, ?),
                    updated_at = ?
                {where_clause}
                """,
                tuple(params),
            )
            if expected_worker_id is not None and cur.rowcount == 0:
                raise RuntimeError("Worker no longer holds the active lease for this forecast job.")
            row = conn.execute(
                "SELECT * FROM llm_forecast_jobs WHERE id = ?",
                (job_id,),
            ).fetchone()
        if row is None:
            raise KeyError(f"Forecast job {job_id} not found.")
        return _row_to_job(row)

    def request_cancel(
        self,
        job_id: str,
        *,
        owner_id: str,
        now: datetime | None = None,
    ) -> ForecastJobRecord | None:
        """Persist a durable cancellation request for an owned job."""
        now_iso = _iso(now or _utc_now())
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM llm_forecast_jobs WHERE id = ? AND owner_id = ?",
                (job_id, owner_id),
            ).fetchone()
            if row is None:
                return None
            if row["status"] in TERMINAL_JOB_STATUSES:
                return _row_to_job(row)
            if row["status"] == "QUEUED":
                conn.execute(
                    """
                    UPDATE llm_forecast_jobs
                    SET status = 'CANCELLED',
                        cancel_requested = 1,
                        terminal_reason = 'USER_CANCELLED',
                        completed_at = ?,
                        updated_at = ?
                    WHERE id = ? AND owner_id = ?
                    """,
                    (now_iso, now_iso, job_id, owner_id),
                )
            else:
                conn.execute(
                    """
                    UPDATE llm_forecast_jobs
                    SET cancel_requested = 1,
                        updated_at = ?
                    WHERE id = ? AND owner_id = ?
                    """,
                    (now_iso, job_id, owner_id),
                )
            updated = conn.execute(
                "SELECT * FROM llm_forecast_jobs WHERE id = ? AND owner_id = ?",
                (job_id, owner_id),
            ).fetchone()
        return _row_to_job(updated) if updated is not None else None

    def list_stale_or_expired_jobs(self, *, now: datetime | None = None) -> list[ForecastJobRecord]:
        now_iso = _iso(now or _utc_now())
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM llm_forecast_jobs
                WHERE status IN ('QUEUED', 'RUNNING')
                  AND (
                    expires_at <= ?
                    OR (status = 'RUNNING' AND (lease_expires_at IS NULL OR lease_expires_at <= ?))
                  )
                ORDER BY created_at ASC
                """,
                (now_iso, now_iso),
            ).fetchall()
        return [_row_to_job(row) for row in rows]
