"""M7 release safeguards: kill switch, operational monitoring, and alert thresholds."""
from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any

from app.forecasting.repository import ForecastJobRepository
from app.forecasting.sequential_runner import ForecastLimits

KILL_SWITCH_SETTING_KEY = "llm_forecast_kill_switch"


def _ensure_settings_table(conn) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS app_settings (
          key TEXT PRIMARY KEY,
          value TEXT NOT NULL
        )
        """
    )


def get_db_kill_switch(repo: ForecastJobRepository) -> bool:
    with repo._connect() as conn:
        _ensure_settings_table(conn)
        row = conn.execute(
            "SELECT value FROM app_settings WHERE key = ?",
            (KILL_SWITCH_SETTING_KEY,),
        ).fetchone()
    if row is None:
        return False
    return str(row["value"]).strip().lower() == "true"


def set_db_kill_switch(repo: ForecastJobRepository, *, active: bool) -> bool:
    """Persist kill-switch state immediately without redeploying or deleting data."""
    value = "true" if active else "false"
    with repo._connect() as conn:
        _ensure_settings_table(conn)
        conn.execute(
            """
            INSERT INTO app_settings (key, value) VALUES (?, ?)
            ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value
            """,
            (KILL_SWITCH_SETTING_KEY, value),
        )
    return active


def is_kill_switch_active(repo: ForecastJobRepository) -> bool:
    env_kill = os.getenv("FORECAST_GEMINI_KILL_SWITCH", "false").strip().lower() == "true"
    if env_kill:
        return True
    return get_db_kill_switch(repo)


def is_llm_forecast_enabled(repo: ForecastJobRepository) -> bool:
    flag_enabled = os.getenv("FORECAST_GEMINI_ENABLED", "false").strip().lower() == "true"
    if not flag_enabled:
        return False
    return not is_kill_switch_active(repo)


def compute_forecast_monitoring(
    repo: ForecastJobRepository,
    *,
    limits: ForecastLimits | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    active_limits = limits or ForecastLimits.from_env()
    current = now or datetime.now(timezone.utc)
    daily_tokens, daily_cost_usd = repo.get_daily_usage(day_utc=current)
    kill_switch = is_kill_switch_active(repo)
    enabled = is_llm_forecast_enabled(repo)

    with repo._connect() as conn:
        job_rows = conn.execute(
            """
            SELECT status, COUNT(*) AS cnt, COALESCE(SUM(retry_count), 0) AS retries
            FROM llm_forecast_jobs
            GROUP BY status
            """
        ).fetchall()
        attempt_row = conn.execute(
            """
            SELECT
              COUNT(*) AS total_attempts,
              SUM(CASE WHEN outcome = 'INVALID_OUTPUT' THEN 1 ELSE 0 END) AS invalid_attempts,
              AVG(latency_ms) AS avg_latency_ms
            FROM llm_forecast_step_attempts
            """
        ).fetchone()

    counts: dict[str, int] = {
        "QUEUED": 0,
        "RUNNING": 0,
        "SUCCEEDED": 0,
        "PARTIAL": 0,
        "FAILED": 0,
        "CANCELLED": 0,
        "EXPIRED": 0,
    }
    total_retries = 0
    for row in job_rows:
        counts[row["status"]] = int(row["cnt"])
        total_retries += int(row["retries"] or 0)

    total_jobs = sum(counts.values())
    terminal_bad = counts["PARTIAL"] + counts["FAILED"]
    partial_or_failed_rate = round(terminal_bad / total_jobs, 6) if total_jobs > 0 else 0.0

    total_attempts = int(attempt_row["total_attempts"] or 0) if attempt_row else 0
    invalid_attempts = int(attempt_row["invalid_attempts"] or 0) if attempt_row else 0
    invalid_output_rate = round(invalid_attempts / total_attempts, 6) if total_attempts > 0 else 0.0
    mean_latency_ms = (
        round(float(attempt_row["avg_latency_ms"]), 2)
        if attempt_row and attempt_row["avg_latency_ms"] is not None
        else None
    )

    alerts: list[str] = []
    if kill_switch:
        alerts.append("KILL_SWITCH_ACTIVE")
    if total_jobs >= 5 and partial_or_failed_rate >= 0.25:
        alerts.append("HIGH_FAILURE_RATE")
    if total_attempts >= 5 and invalid_output_rate >= 0.15:
        alerts.append("HIGH_INVALID_OUTPUT_RATE")
    if (
        daily_tokens >= active_limits.daily_token_cap * 0.8
        or daily_cost_usd >= active_limits.daily_cost_cap_usd * 0.8
    ):
        alerts.append("DAILY_BUDGET_NEAR_CAP")

    return {
        "enabled": enabled,
        "kill_switch_active": kill_switch,
        "total_jobs": total_jobs,
        "status_counts": counts,
        "partial_or_failed_rate": partial_or_failed_rate,
        "invalid_output_rate": invalid_output_rate,
        "total_retries": total_retries,
        "mean_latency_ms": mean_latency_ms,
        "daily_tokens": daily_tokens,
        "daily_token_cap": active_limits.daily_token_cap,
        "daily_cost_usd": round(daily_cost_usd, 6),
        "daily_cost_cap_usd": active_limits.daily_cost_cap_usd,
        "alerts": alerts,
    }
