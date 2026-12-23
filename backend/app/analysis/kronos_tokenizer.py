"""Deterministic Kronos-style K-line tokenizer and candle reconstructor.

Performs all z-score normalization, ATR scaling, wick/body ratio decomposition,
and inverse normalization in Python so Gemini only performs sequence prediction.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import math
from typing import Any

INTERVAL_SECONDS: dict[str, int] = {
    "1m": 60,
    "3m": 180,
    "5m": 300,
    "15m": 900,
    "30m": 1800,
    "1h": 3600,
    "2h": 7200,
    "4h": 14400,
    "6h": 21600,
    "8h": 28800,
    "12h": 43200,
    "1d": 86400,
    "3d": 259200,
    "1w": 604800,
    "1M": 2592000,
}


def _clamp(value: float, low: float, high: float) -> float:
    return min(high, max(low, value))


def _mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _std(values: list[float], avg: float) -> float:
    if len(values) < 2:
        return 1e-6
    variance = sum((v - avg) ** 2 for v in values) / len(values)
    return max(math.sqrt(variance), 1e-6)


def _compute_atr14(candles: list[dict[str, Any]]) -> float:
    if len(candles) < 2:
        c = candles[0]
        return max(float(c["high"]) - float(c["low"]), float(c["close"]) * 0.005)
    trs: list[float] = []
    for i in range(1, len(candles)):
        cur = candles[i]
        prev_close = float(candles[i - 1]["close"])
        high = float(cur["high"])
        low = float(cur["low"])
        trs.append(max(high - low, abs(high - prev_close), abs(low - prev_close)))
    period = min(14, len(trs))
    atr = _mean(trs[:period])
    for tr in trs[period:]:
        atr = (atr * (period - 1) + tr) / period
    last_close = float(candles[-1]["close"]) or 1.0
    return max(atr, last_close * 0.0005)


def tokenize_candles(candles: list[dict[str, Any]], technical: dict[str, Any] | None = None, lookback: int = 60) -> dict[str, Any]:
    """Encode OHLCV candles into normalized coarse + fine K-line tokens."""
    if not candles:
        raise ValueError("At least one candle is required for tokenization.")

    window = candles[-max(lookback, 20):]
    tech_atr = (technical or {}).get("atr_14")
    atr14 = float(tech_atr) if tech_atr and float(tech_atr) > 0 else _compute_atr14(window)
    last_candle = window[-1]
    last_close = float(last_candle["close"])
    last_time = str(last_candle["time"])

    log_returns: list[float] = []
    for i in range(1, len(window)):
        prev_c = max(float(window[i - 1]["close"]), 1e-8)
        cur_c = max(float(window[i]["close"]), 1e-8)
        log_returns.append(math.log(cur_c / prev_c))
    ret_mean = _mean(log_returns)
    ret_std = _std(log_returns, ret_mean)

    volumes = [max(float(c.get("volume") or 0), 0.0) for c in window]
    vol_slice = volumes[-20:]
    vol_mean = _mean(vol_slice)
    vol_std = _std(vol_slice, vol_mean)

    encoded_slice = window[-lookback:]
    compact_sequence: list[str] = []
    base_offset = len(window) - len(encoded_slice)

    for idx, candle in enumerate(encoded_slice):
        o = float(candle["open"])
        h = float(candle["high"])
        l = float(candle["low"])
        c = float(candle["close"])
        v = max(float(candle.get("volume") or 0), 0.0)

        g_idx = base_offset + idx
        prev_c = max(float(window[g_idx - 1]["close"]), 1e-8) if g_idx > 0 else max(o, 1e-8)
        log_ret = math.log(max(c, 1e-8) / prev_c)
        ret_z = round(_clamp((log_ret - ret_mean) / ret_std, -4.0, 4.0), 2)

        rng = max(h - l, 1e-8)
        range_atr = round(_clamp(rng / atr14, 0.0, 6.0), 2)
        body = c - o
        body_ratio = round(_clamp(body / rng, -1.0, 1.0), 2)
        upper_wick = round(_clamp((h - max(o, c)) / rng, 0.0, 1.0), 2)
        lower_wick = round(_clamp((min(o, c) - l) / rng, 0.0, 1.0), 2)
        vol_z = round(_clamp((v - vol_mean) / vol_std, -3.0, 5.0), 2)

        direction = "DOJI" if abs(body) <= rng * 0.1 else ("BULL" if body > 0 else "BEAR")
        regime = "EXP" if range_atr >= 1.5 else ("COMP" if range_atr <= 0.65 else "NORM")
        offset = idx - len(encoded_slice)
        compact_sequence.append(
            f"t{offset}|{direction}|{regime}|rz:{ret_z}|ra:{range_atr}|b:{body_ratio}|uw:{upper_wick}|lw:{lower_wick}|vz:{vol_z}"
        )

    ma = (technical or {}).get("moving_averages") or {}
    support = (technical or {}).get("support") or {}
    resistance = (technical or {}).get("resistance") or {}

    return {
        "version": "kronos-tok-v1",
        "lookback_count": len(compact_sequence),
        "last_close": last_close,
        "last_time": last_time,
        "atr_14": round(atr14, 6),
        "atr_pct": round((atr14 / max(last_close, 1e-8)) * 100.0, 3),
        "ret_mean": round(ret_mean, 6),
        "ret_std": round(ret_std, 6),
        "indicators": {
            "rsi_14": (technical or {}).get("rsi_14"),
            "macd_histogram": ((technical or {}).get("macd") or {}).get("histogram"),
            "ema20_dist_atr": round((last_close - float(ma["ema_20"])) / atr14, 2) if ma.get("ema_20") is not None else None,
            "ema50_dist_atr": round((last_close - float(ma["ema_50"])) / atr14, 2) if ma.get("ema_50") is not None else None,
            "support_price": support.get("price"),
            "support_dist_atr": round((last_close - float(support["price"])) / atr14, 2) if support.get("price") is not None else None,
            "resistance_price": resistance.get("price"),
            "resistance_dist_atr": round((float(resistance["price"]) - last_close) / atr14, 2) if resistance.get("price") is not None else None,
            "market_structure": (technical or {}).get("market_structure", "unknown"),
        },
        "compact_sequence": compact_sequence,
    }


def reconstruct_forecast_candles(
    raw_steps: list[dict[str, Any]],
    tokenizer_summary: dict[str, Any],
    interval: str = "1h",
    horizon: int = 10,
) -> dict[str, Any]:
    """Deterministically reconstruct OHLC candles & p10/p90 bands from ATR-normalized steps."""
    step_seconds = INTERVAL_SECONDS.get(interval, 3600)
    last_close = float(tokenizer_summary["last_close"])
    atr = max(float(tokenizer_summary["atr_14"]), last_close * 0.0005)
    try:
        origin_dt = datetime.fromisoformat(str(tokenizer_summary["last_time"]).replace("Z", "+00:00"))
    except ValueError:
        origin_dt = datetime.now(timezone.utc)

    steps = (raw_steps or [])[:horizon]
    prev_close = last_close
    clamped = 0
    predicted: list[dict[str, Any]] = []

    for index, step in enumerate(steps):
        raw_delta = float(step.get("delta_close_atr", 0.0) or 0.0)
        delta_atr = _clamp(raw_delta, -2.75, 2.75)
        if delta_atr != raw_delta:
            clamped += 1

        raw_range = float(step.get("range_atr", 1.0) or 1.0)
        range_atr = _clamp(raw_range, 0.2, 3.5)
        if range_atr != raw_range:
            clamped += 1

        uw_ratio = _clamp(float(step.get("upper_wick_ratio", 0.2) or 0.2), 0.0, 0.8)
        lw_ratio = _clamp(float(step.get("lower_wick_ratio", 0.2) or 0.2), 0.0, 0.8)

        open_px = prev_close
        close_px = max(1e-8, prev_close + delta_atr * atr)
        body = abs(close_px - open_px)
        total_range = max(body, range_atr * atr)
        wick_budget = max(0.0, total_range - body)
        wick_sum = uw_ratio + lw_ratio
        upper_wick = wick_budget * (uw_ratio / wick_sum) if wick_sum > 0 else wick_budget * 0.5
        lower_wick = wick_budget * (lw_ratio / wick_sum) if wick_sum > 0 else wick_budget * 0.5

        high_px = max(open_px, close_px) + upper_wick
        low_px = max(1e-8, min(open_px, close_px) - lower_wick)

        cum_offset_atr = (close_px - last_close) / atr
        raw_p10 = step.get("p10_close_atr")
        raw_p90 = step.get("p90_close_atr")
        p10_atr = min(float(raw_p10), cum_offset_atr) if raw_p10 is not None else cum_offset_atr - 0.8 * math.sqrt(index + 1)
        p90_atr = max(float(raw_p90), cum_offset_atr) if raw_p90 is not None else cum_offset_atr + 0.8 * math.sqrt(index + 1)

        p10_px = max(1e-8, last_close + p10_atr * atr)
        p90_px = max(p10_px, last_close + p90_atr * atr)

        prev_close = close_px
        ts = (origin_dt + timedelta(seconds=(index + 1) * step_seconds)).isoformat()

        predicted.append({
            "step": index + 1,
            "time": ts,
            "open": round(open_px, 6),
            "high": round(high_px, 6),
            "low": round(low_px, 6),
            "close": round(close_px, 6),
            "p10": round(p10_px, 6),
            "p90": round(p90_px, 6),
            "delta_close_atr": round(delta_atr, 3),
        })

    expected_return_pct = round(((predicted[-1]["close"] - last_close) / last_close) * 100.0, 3) if predicted else 0.0
    return {
        "candles": predicted,
        "validation_status": "CLAMPED" if clamped > 0 else "VALIDATED",
        "clamped_fields": clamped,
        "expected_return_pct": expected_return_pct,
    }
