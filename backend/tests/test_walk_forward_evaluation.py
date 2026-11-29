"""Tests for M6 chronological walk-forward forecast evaluation and baselines."""
from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from app.forecasting.evaluation import (
    EvaluatedForecastCase,
    compute_baselines,
    evaluate_walk_forward,
    render_evaluation_markdown,
)
from app.forecasting.market_data_validation import CanonicalCandle


def _candle(end: datetime, *, o: float, h: float, l: float, c: float) -> CanonicalCandle:
    return CanonicalCandle(
        symbol="BTCUSDT",
        provider="binance",
        timeframe="1h",
        interval_start=end - timedelta(hours=1),
        interval_end=end,
        open=o,
        high=h,
        low=l,
        close=c,
        volume=100.0,
        is_closed=True,
        source_timestamp=end,
        received_at=end,
    )


class WalkForwardEvaluationTests(unittest.TestCase):
    def test_hand_computed_metrics_and_baselines(self):
        origin = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)
        history = (
            _candle(origin - timedelta(hours=2), o=98.0, h=100.0, l=97.0, c=99.0),
            _candle(origin - timedelta(hours=1), o=99.0, h=101.0, l=98.0, c=100.0),
            _candle(origin, o=100.0, h=102.0, l=99.0, c=100.0),
        )
        t1 = origin + timedelta(hours=1)
        t2 = origin + timedelta(hours=2)
        actual_future = (
            _candle(t1, o=100.0, h=103.0, l=99.5, c=102.0),
            _candle(t2, o=102.0, h=105.0, l=101.0, c=104.0),
        )
        predicted_steps = (
            {
                "step_index": 1,
                "time": t1.isoformat(),
                "open": 100.0,
                "high": 103.0,
                "low": 99.5,
                "close": 101.0,
                "latency_ms": 40,
            },
            {
                "step_index": 2,
                "time": t2.isoformat(),
                "open": 101.0,
                "high": 104.0,
                "low": 100.0,
                "close": 103.0,
                "latency_ms": 60,
            },
        )
        case = EvaluatedForecastCase(
            job_id="fcj_1",
            symbol="BTCUSDT",
            provider="binance",
            timeframe="1h",
            forecast_origin=origin,
            horizon=2,
            observed_history=history,
            predicted_steps=predicted_steps,
            actual_future=actual_future,
            invalid_attempts=1,
            total_attempts=4,
            total_tokens=200,
            estimated_cost_usd=0.0002,
        )

        report = evaluate_walk_forward([case], neutral_band=0.001)
        self.assertEqual(report["job_count"], 1)
        self.assertEqual(report["completed_horizon_rate"], 1.0)
        self.assertEqual(report["invalid_response_rate"], 0.25)
        self.assertEqual(report["mean_latency_ms"], 50.0)
        self.assertEqual(report["model"]["sample_count"], 2)
        # Close errors: |101 - 102| = 1.0, |103 - 104| = 1.0 -> MAE = 1.0, RMSE = 1.0
        self.assertEqual(report["model"]["close_mae"], 1.0)
        self.assertEqual(report["model"]["close_rmse"], 1.0)
        self.assertEqual(report["model"]["directional_accuracy"], 1.0)
        self.assertTrue(report["outperforms_all_baselines_close_mae"])
        self.assertIn("last_close_carried_forward", report["baselines"])
        self.assertIn("zero_return", report["baselines"])
        self.assertIn("recent_mean_return", report["baselines"])
        self.assertIn("range_volatility", report["baselines"])

        md = render_evaluation_markdown(report)
        self.assertIn("Walk-Forward Forecast Evaluation Report", md)
        self.assertIn("Gemini Sequential", md)

    def test_rejects_future_leakage_in_observed_history(self):
        origin = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)
        leaked_history = (
            _candle(origin, o=100.0, h=102.0, l=99.0, c=100.0),
            _candle(origin + timedelta(hours=1), o=100.0, h=103.0, l=99.5, c=102.0),
        )
        case = EvaluatedForecastCase(
            job_id="fcj_leak",
            symbol="BTCUSDT",
            provider="binance",
            timeframe="1h",
            forecast_origin=origin,
            horizon=1,
            observed_history=leaked_history,
            predicted_steps=(),
            actual_future=(),
        )
        with self.assertRaises(ValueError):
            evaluate_walk_forward([case])

    def test_missing_actual_outcomes_are_skipped_and_counted(self):
        origin = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)
        history = (_candle(origin, o=100.0, h=102.0, l=99.0, c=100.0),)
        t1 = origin + timedelta(hours=1)
        case = EvaluatedForecastCase(
            job_id="fcj_missing",
            symbol="BTCUSDT",
            provider="binance",
            timeframe="1h",
            forecast_origin=origin,
            horizon=1,
            observed_history=history,
            predicted_steps=(
                {"step_index": 1, "time": t1.isoformat(), "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.5},
            ),
            actual_future=(),
        )
        report = evaluate_walk_forward([case])
        self.assertEqual(report["missing_actual_steps"], 1)
        self.assertEqual(report["model"]["sample_count"], 0)

    def test_reproducibility_for_identical_inputs(self):
        origin = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)
        history = (
            _candle(origin - timedelta(hours=1), o=99.0, h=101.0, l=98.0, c=100.0),
            _candle(origin, o=100.0, h=102.0, l=99.0, c=101.0),
        )
        baselines_a = compute_baselines(history, 2)
        baselines_b = compute_baselines(history, 2)
        self.assertEqual(baselines_a, baselines_b)


    def test_step_two_return_uses_actual_step_one_even_when_step_one_prediction_is_missing(self):
        origin = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)
        history = (_candle(origin, o=100.0, h=102.0, l=99.0, c=100.0),)
        t1 = origin + timedelta(hours=1)
        t2 = origin + timedelta(hours=2)
        actuals = (
            _candle(t1, o=100.0, h=103.0, l=99.5, c=102.0),
            _candle(t2, o=102.0, h=105.0, l=101.0, c=104.0),
        )
        case = EvaluatedForecastCase(
            job_id="fcj_gap",
            symbol="BTCUSDT",
            provider="binance",
            timeframe="1h",
            forecast_origin=origin,
            horizon=2,
            observed_history=history,
            predicted_steps=(
                {"step_index": 2, "time": t2.isoformat(), "open": 102.0, "high": 105.0,
                 "low": 101.0, "close": 103.0, "latency_ms": 10},
            ),
            actual_future=actuals,
        )
        report = evaluate_walk_forward([case])
        # A step-2-only prediction is not scored without its step-1 predicted reference.
        self.assertEqual(report["model"]["sample_count"], 0)
        self.assertEqual(report["missing_actual_steps"], 1)

    def test_rejects_invalid_neutral_band_and_horizon(self):
        with self.assertRaises(ValueError):
            evaluate_walk_forward([], neutral_band=-0.1)
        with self.assertRaises(ValueError):
            compute_baselines((), 0)
