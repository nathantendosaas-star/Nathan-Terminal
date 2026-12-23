import test from "node:test";
import assert from "node:assert/strict";
import { tokenizeCandles, reconstructForecastCandles } from "../api/_lib/kronos-tokenizer.js";

function makeCandles(count = 65) {
  const start = Date.parse("2026-12-01T00:00:00Z");
  const rows = [];
  let price = 100;
  for (let i = 0; i < count; i += 1) {
    const open = price;
    const close = open + (i % 3 === 0 ? -0.4 : 0.7);
    const high = Math.max(open, close) + 0.5;
    const low = Math.min(open, close) - 0.5;
    rows.push({
      time: new Date(start + i * 3600 * 1000).toISOString(),
      open,
      high,
      low,
      close,
      volume: 1000 + i * 10,
    });
    price = close;
  }
  return rows;
}

test("tokenizeCandles produces compact coarse/fine tokens", () => {
  const candles = makeCandles(70);
  const res = tokenizeCandles(candles, { atr_14: 1.2, rsi_14: 58, market_structure: "higher_highs_higher_lows" }, 60);
  assert.equal(res.lookback_count, 60);
  assert.equal(res.compact_sequence.length, 60);
  assert.match(res.compact_sequence[0], /^t-60\|(BULL|BEAR|DOJI)\|(EXP|NORM|COMP)\|rz:/);
});

test("reconstructForecastCandles enforces OHLC invariants and horizon=10", () => {
  const candles = makeCandles(65);
  const tok = tokenizeCandles(candles, { atr_14: 1.5 }, 60);
  const rawSteps = Array.from({ length: 10 }, (_, idx) => ({
    step: idx + 1,
    delta_close_atr: idx === 0 ? 5.0 : 0.25, // step 1 should be clamped
    range_atr: 1.1,
    upper_wick_ratio: 0.2,
    lower_wick_ratio: 0.2,
    p10_close_atr: -0.5 * (idx + 1),
    p90_close_atr: 0.8 * (idx + 1),
  }));
  const out = reconstructForecastCandles(rawSteps, tok, "1h", 10);
  assert.equal(out.candles.length, 10);
  assert.equal(out.validation_status, "CLAMPED");
  for (const c of out.candles) {
    assert.ok(c.low <= Math.min(c.open, c.close));
    assert.ok(c.high >= Math.max(c.open, c.close));
    assert.ok(c.p10 <= c.p90);
  }
});
