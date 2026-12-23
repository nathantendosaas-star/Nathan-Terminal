import unittest

from app.analysis.kronos_tokenizer import reconstruct_forecast_candles, tokenize_candles


def _sample_candles(count: int = 65) -> list[dict]:
    rows = []
    price = 100.0
    for i in range(count):
        open_px = price
        close_px = open_px + (-0.4 if i % 3 == 0 else 0.7)
        rows.append({
            "time": f"2026-12-01T{i % 24:02d}:00:00+00:00",
            "open": open_px,
            "high": max(open_px, close_px) + 0.5,
            "low": min(open_px, close_px) - 0.5,
            "close": close_px,
            "volume": 1000.0 + i * 10.0,
        })
        price = close_px
    return rows


class KronosTokenizerTests(unittest.TestCase):
    def test_tokenize_candles_outputs_compact_coarse_fine_sequence(self):
        candles = _sample_candles(70)
        tok = tokenize_candles(candles, {"atr_14": 1.2, "rsi_14": 58.0, "market_structure": "higher_highs_higher_lows"}, lookback=60)
        self.assertEqual(tok["lookback_count"], 60)
        self.assertEqual(len(tok["compact_sequence"]), 60)
        self.assertTrue(tok["compact_sequence"][0].startswith("t-60|"))

    def test_reconstruct_forecast_candles_enforces_ohlc_invariants(self):
        candles = _sample_candles(65)
        tok = tokenize_candles(candles, {"atr_14": 1.5}, lookback=60)
        steps = [
            {
                "step": i + 1,
                "delta_close_atr": 5.0 if i == 0 else 0.25,
                "range_atr": 1.1,
                "upper_wick_ratio": 0.2,
                "lower_wick_ratio": 0.2,
                "p10_close_atr": -0.5 * (i + 1),
                "p90_close_atr": 0.8 * (i + 1),
            }
            for i in range(10)
        ]
        out = reconstruct_forecast_candles(steps, tok, interval="1h", horizon=10)
        self.assertEqual(len(out["candles"]), 10)
        self.assertEqual(out["validation_status"], "CLAMPED")
        for c in out["candles"]:
            self.assertLessEqual(c["low"], min(c["open"], c["close"]))
            self.assertGreaterEqual(c["high"], max(c["open"], c["close"]))
            self.assertLessEqual(c["p10"], c["p90"])


if __name__ == "__main__":
    unittest.main()
