"""Reproducible chronological walk-forward forecast evaluation and baseline suite.

Evaluates saved LLM forecast jobs/steps against subsequently observed candles
without mutating jobs or leaking future observations into forecast origins.
"""
from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from statistics import mean
from typing import Any, Sequence

from app.forecasting.market_data_validation import CanonicalCandle, parse_utc


@dataclass(frozen=True)
class EvaluatedForecastCase:
    """One immutable forecast origin paired with predicted steps and later actuals."""

    job_id: str
    symbol: str
    provider: str
    timeframe: str
    forecast_origin: datetime
    horizon: int
    observed_history: tuple[CanonicalCandle, ...]
    predicted_steps: tuple[dict[str, Any], ...]
    actual_future: tuple[CanonicalCandle, ...]
    invalid_attempts: int = 0
    total_attempts: int = 0
    total_tokens: int = 0
    estimated_cost_usd: float = 0.0


def _direction(ret: float, neutral_band: float) -> int:
    if ret > neutral_band:
        return 1
    if ret < -neutral_band:
        return -1
    return 0


def _volatility_regime(history: Sequence[CanonicalCandle]) -> str:
    if len(history) < 3:
        return "unknown"
    returns = [
        abs((history[i].close / history[i - 1].close) - 1.0)
        for i in range(1, len(history))
        if history[i - 1].close > 0
    ]
    if not returns:
        return "unknown"
    avg_abs_ret = mean(returns)
    if avg_abs_ret < 0.005:
        return "low"
    if avg_abs_ret < 0.015:
        return "medium"
    return "high"


def compute_baselines(
    history: Sequence[CanonicalCandle],
    horizon: int,
) -> dict[str, list[dict[str, float]]]:
    """Compute the four required deterministic baseline paths from observed history only."""
    if not history:
        raise ValueError("Observed history must not be empty.")
    if not isinstance(horizon, int) or isinstance(horizon, bool) or horizon < 1:
        raise ValueError("horizon must be a positive integer.")
    last = history[-1]
    last_close = last.close
    recent = history[-min(20, len(history)):]
    returns = [
        (recent[i].close / recent[i - 1].close) - 1.0
        for i in range(1, len(recent))
        if recent[i - 1].close > 0
    ]
    mean_ret = mean(returns) if returns else 0.0
    mean_range = mean((c.high - c.low) for c in recent)

    last_close_path: list[dict[str, float]] = []
    zero_ret_path: list[dict[str, float]] = []
    mean_ret_path: list[dict[str, float]] = []
    range_vol_path: list[dict[str, float]] = []

    prev_mean_close = last_close
    for _ in range(horizon):
        last_close_path.append({
            "open": last_close,
            "high": last_close,
            "low": last_close,
            "close": last_close,
        })
        zero_ret_path.append({
            "open": last_close,
            "high": last_close,
            "low": last_close,
            "close": last_close,
        })
        next_mean_close = max(1e-9, prev_mean_close * (1.0 + mean_ret))
        mean_ret_path.append({
            "open": prev_mean_close,
            "high": max(prev_mean_close, next_mean_close),
            "low": min(prev_mean_close, next_mean_close),
            "close": next_mean_close,
        })
        prev_mean_close = next_mean_close

        half_range = max(0.0, mean_range / 2.0)
        range_vol_path.append({
            "open": last_close,
            "high": last_close + half_range,
            "low": max(1e-9, last_close - half_range),
            "close": last_close,
        })

    return {
        "last_close_carried_forward": last_close_path,
        "zero_return": zero_ret_path,
        "recent_mean_return": mean_ret_path,
        "range_volatility": range_vol_path,
    }


def _validate_chronology_and_no_leakage(case: EvaluatedForecastCase) -> None:
    origin = parse_utc(case.forecast_origin)
    if case.horizon < 1:
        raise ValueError("horizon must be a positive integer.")
    if case.total_attempts < 0 or case.invalid_attempts < 0 or case.invalid_attempts > case.total_attempts:
        raise ValueError("Attempt counters must satisfy 0 <= invalid_attempts <= total_attempts.")
    if case.total_tokens < 0 or case.estimated_cost_usd < 0 or not math.isfinite(case.estimated_cost_usd):
        raise ValueError("Token and cost totals must be finite and non-negative.")
    for i, candle in enumerate(case.observed_history):
        if candle.interval_end > origin:
            raise ValueError("Future leakage detected: observed_history contains candle after forecast_origin.")
        if i > 0 and candle.interval_end <= case.observed_history[i - 1].interval_end:
            raise ValueError("observed_history must be strictly chronologically ordered.")
    for i, candle in enumerate(case.actual_future):
        if candle.interval_end <= origin:
            raise ValueError("actual_future must contain only intervals strictly after forecast_origin.")
        if i > 0 and candle.interval_end <= case.actual_future[i - 1].interval_end:
            raise ValueError("actual_future must be strictly chronologically ordered.")


def _aggregate_step_errors(
    records: list[dict[str, float]],
    *,
    neutral_band: float,
) -> dict[str, Any]:
    if not records:
        return {
            "sample_count": 0,
            "close_mae": None,
            "close_rmse": None,
            "open_mae": None,
            "high_mae": None,
            "low_mae": None,
            "return_mae": None,
            "directional_accuracy": None,
            "range_error": None,
        }
    n = len(records)
    close_errs = [abs(r["pred_close"] - r["actual_close"]) for r in records]
    sq_errs = [(r["pred_close"] - r["actual_close"]) ** 2 for r in records]
    open_errs = [abs(r["pred_open"] - r["actual_open"]) for r in records]
    high_errs = [abs(r["pred_high"] - r["actual_high"]) for r in records]
    low_errs = [abs(r["pred_low"] - r["actual_low"]) for r in records]
    ret_errs = [abs(r["pred_return"] - r["actual_return"]) for r in records]
    range_errs = [abs(r["pred_range_pct"] - r["actual_range_pct"]) for r in records]
    dir_hits = [
        1.0 if _direction(r["pred_return"], neutral_band) == _direction(r["actual_return"], neutral_band) else 0.0
        for r in records
    ]
    return {
        "sample_count": n,
        "close_mae": round(sum(close_errs) / n, 8),
        "close_rmse": round(math.sqrt(sum(sq_errs) / n), 8),
        "open_mae": round(sum(open_errs) / n, 8),
        "high_mae": round(sum(high_errs) / n, 8),
        "low_mae": round(sum(low_errs) / n, 8),
        "return_mae": round(sum(ret_errs) / n, 8),
        "directional_accuracy": round(sum(dir_hits) / n, 6),
        "range_error": round(sum(range_errs) / n, 8),
    }


def evaluate_walk_forward(
    cases: Sequence[EvaluatedForecastCase],
    *,
    neutral_band: float = 0.001,
) -> dict[str, Any]:
    """Run deterministic, chronological walk-forward evaluation across saved cases."""
    if not math.isfinite(neutral_band) or neutral_band < 0:
        raise ValueError("neutral_band must be finite and non-negative.")
    ordered_cases = sorted(cases, key=lambda c: (parse_utc(c.forecast_origin), c.job_id))

    model_records: list[dict[str, Any]] = []
    baseline_records: dict[str, list[dict[str, float]]] = defaultdict(list)

    total_jobs = len(ordered_cases)
    completed_horizons = 0
    total_invalid_attempts = 0
    total_attempts = 0
    latencies: list[int] = []
    total_tokens = 0
    total_cost_usd = 0.0
    missing_actual_steps = 0

    for case in ordered_cases:
        _validate_chronology_and_no_leakage(case)
        if not case.observed_history:
            continue

        total_invalid_attempts += case.invalid_attempts
        total_attempts += case.total_attempts
        total_tokens += case.total_tokens
        total_cost_usd += case.estimated_cost_usd
        if len(case.predicted_steps) >= case.horizon:
            completed_horizons += 1

        regime = _volatility_regime(case.observed_history)
        baselines = compute_baselines(case.observed_history, case.horizon)
        actual_by_ts = {c.interval_end.isoformat(): c for c in case.actual_future}
        origin_close = case.observed_history[-1].close
        predicted_by_index: dict[int, dict[str, Any]] = {}
        for step in case.predicted_steps:
            try:
                step_index = int(step["step_index"])
            except (KeyError, TypeError, ValueError) as exc:
                raise ValueError("Every predicted step must have an integer step_index.") from exc
            if step_index < 1 or step_index > case.horizon or step_index in predicted_by_index:
                raise ValueError("Predicted step indices must be unique and within the requested horizon.")
            step_time = parse_utc(step["time"])
            if step_time <= parse_utc(case.forecast_origin):
                raise ValueError("Predicted step time must be after forecast_origin.")
            predicted_by_index[step_index] = step

        for step_idx in range(1, case.horizon + 1):
            pred = predicted_by_index.get(step_idx)
            if pred is None:
                continue
            target_ts = parse_utc(pred["time"]).isoformat()
            actual = actual_by_ts.get(target_ts)
            if actual is None or actual.close <= 0:
                missing_actual_steps += 1
                continue
            if step_idx == 1:
                actual_ref_close = origin_close
            else:
                previous_actuals = [c for c in case.actual_future if c.interval_end < actual.interval_end]
                actual_ref_close = previous_actuals[-1].close if previous_actuals else origin_close
            if actual_ref_close <= 0:
                missing_actual_steps += 1
                continue
            if step_idx > 1 and (step_idx - 1) not in predicted_by_index:
                missing_actual_steps += 1
                continue

            if pred.get("latency_ms") is not None:
                latencies.append(int(pred["latency_ms"]))

            pred_ref_close = origin_close if step_idx == 1 else float(
                next(s["close"] for s in case.predicted_steps if int(s["step_index"]) == step_idx - 1)
            )
            pred_return = (float(pred["close"]) / pred_ref_close) - 1.0 if pred_ref_close > 0 else 0.0
            actual_return = (actual.close / actual_ref_close) - 1.0
            pred_range_pct = (float(pred["high"]) - float(pred["low"])) / float(pred["close"])
            actual_range_pct = (actual.high - actual.low) / actual.close

            record = {
                "asset": case.symbol,
                "timeframe": case.timeframe,
                "regime": regime,
                "step_index": step_idx,
                "pred_open": float(pred["open"]),
                "pred_high": float(pred["high"]),
                "pred_low": float(pred["low"]),
                "pred_close": float(pred["close"]),
                "actual_open": actual.open,
                "actual_high": actual.high,
                "actual_low": actual.low,
                "actual_close": actual.close,
                "pred_return": pred_return,
                "actual_return": actual_return,
                "pred_range_pct": pred_range_pct,
                "actual_range_pct": actual_range_pct,
            }
            model_records.append(record)

            for b_name, b_path in baselines.items():
                b_step = b_path[step_idx - 1]
                b_ref = origin_close if step_idx == 1 else b_path[step_idx - 2]["close"]
                b_ret = (b_step["close"] / b_ref) - 1.0 if b_ref > 0 else 0.0
                b_range_pct = (b_step["high"] - b_step["low"]) / b_step["close"]
                baseline_records[b_name].append({
                    "pred_open": b_step["open"],
                    "pred_high": b_step["high"],
                    "pred_low": b_step["low"],
                    "pred_close": b_step["close"],
                    "actual_open": actual.open,
                    "actual_high": actual.high,
                    "actual_low": actual.low,
                    "actual_close": actual.close,
                    "pred_return": b_ret,
                    "actual_return": actual_return,
                    "pred_range_pct": b_range_pct,
                    "actual_range_pct": actual_range_pct,
                })


    model_metrics = _aggregate_step_errors(model_records, neutral_band=neutral_band)
    baseline_metrics = {
        name: _aggregate_step_errors(recs, neutral_band=neutral_band)
        for name, recs in baseline_records.items()
    }

    segments = {
        "by_asset": {},
        "by_timeframe": {},
        "by_volatility_regime": {},
        "by_horizon_step": {},
    }
    for key_name, seg_key in (
        ("asset", "by_asset"),
        ("timeframe", "by_timeframe"),
        ("regime", "by_volatility_regime"),
        ("step_index", "by_horizon_step"),
    ):
        grouped: dict[str, list[dict[str, float]]] = defaultdict(list)
        for rec in model_records:
            grouped[str(rec[key_name])].append(rec)
        segments[seg_key] = {
            k: _aggregate_step_errors(v, neutral_band=neutral_band)
            for k, v in sorted(grouped.items())
        }

    outperforms_all_close_mae = False
    if model_metrics["close_mae"] is not None and baseline_metrics:
        baseline_maes = [m["close_mae"] for m in baseline_metrics.values() if m["close_mae"] is not None]
        outperforms_all_close_mae = bool(baseline_maes) and model_metrics["close_mae"] < min(baseline_maes)

    return {
        "neutral_band": neutral_band,
        "job_count": total_jobs,
        "completed_horizon_rate": round(completed_horizons / total_jobs, 6) if total_jobs else None,
        "invalid_response_rate": round(total_invalid_attempts / total_attempts, 6) if total_attempts else 0.0,
        "missing_actual_steps": missing_actual_steps,
        "mean_latency_ms": round(sum(latencies) / len(latencies), 2) if latencies else None,
        "total_tokens": total_tokens,
        "total_cost_usd": round(total_cost_usd, 6),
        "model": model_metrics,
        "baselines": baseline_metrics,
        "outperforms_all_baselines_close_mae": outperforms_all_close_mae,
        "segments": segments,
    }


def render_evaluation_markdown(report: dict[str, Any]) -> str:
    """Render a concise human-readable walk-forward evaluation report."""
    model = report["model"]
    lines = [
        "# Walk-Forward Forecast Evaluation Report",
        "",
        f"- **Jobs evaluated:** {report['job_count']}",
        f"- **Matched step samples:** {model['sample_count']}",
        f"- **Missing actual steps skipped:** {report['missing_actual_steps']}",
        f"- **Completed horizon rate:** {report['completed_horizon_rate']}",
        f"- **Invalid response rate:** {report['invalid_response_rate']}",
        f"- **Mean step latency (ms):** {report['mean_latency_ms']}",
        f"- **Total tokens:** {report['total_tokens']} (estimated ${report['total_cost_usd']})",
        f"- **Outperforms all baselines on Close MAE:** {'YES' if report['outperforms_all_baselines_close_mae'] else 'NO'}",
        "",
        "## Model vs. Baselines",
        "",
        "| Model / Baseline | Samples | Close MAE | Close RMSE | Return MAE | Dir. Accuracy |",
        "|---|---:|---:|---:|---:|---:|",
        f"| Gemini Sequential | {model['sample_count']} | {model['close_mae']} | {model['close_rmse']} | {model['return_mae']} | {model['directional_accuracy']} |",
    ]
    for name, bm in report["baselines"].items():
        lines.append(
            f"| {name} | {bm['sample_count']} | {bm['close_mae']} | {bm['close_rmse']} | {bm['return_mae']} | {bm['directional_accuracy']} |"
        )
    lines.extend([
        "",
        "## Limitations",
        "- Walk-forward evaluation measures historical fit only and does not prove future profitability.",
        "- Missing actual intervals are excluded from error metrics and reported explicitly.",
    ])
    return "\n".join(lines)
