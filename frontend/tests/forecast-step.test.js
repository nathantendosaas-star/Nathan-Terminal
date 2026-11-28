import test from "node:test";
import assert from "node:assert/strict";

import {
  buildForecastPrompt,
  extractGeminiResponse,
  FORECAST_MODELS,
  FORECAST_STEP_SCHEMA,
  validateForecastStepRequest,
} from "../server/forecast-step.js";

function makeContext() {
  return {
    schema_version: "market-context.v1",
    feature_version: "ohlcv-features.v1",
    symbol: "BTCUSDT",
    provider: "BINANCE_SPOT",
    timeframe: "1h",
    price_unit: "USDT",
    volume_unit: "BTC",
    observed_from: "2026-01-01T00:00:00Z",
    observed_to: "2026-01-01T02:00:00Z",
    snapshot_created_at: "2026-01-01T02:00:01Z",
    last_closed_candle_at: "2026-01-01T02:00:00Z",
    snapshot_hash: "a".repeat(64),
    candles: [{ open: 100, high: 102, low: 99, close: 101, return_pct: 1 }],
    data_quality: { candle_count: 1 },
    freshness: { status: "fresh" },
    missing_intervals: [],
  };
}

function makeRequest(overrides = {}) {
  return {
    context: makeContext(),
    step: 1,
    horizon: 3,
    target_timestamp: "2026-01-01T03:00:00Z",
    model: "gemini-3.8-flash",
    prior_predicted_steps: [],
    ...overrides,
  };
}

test("allows only the configured Gemini Flash model IDs", () => {
  assert.deepEqual(FORECAST_MODELS, ["gemini-3.8-flash", "gemini-3.6-flash"]);
  assert.equal(validateForecastStepRequest(makeRequest()).model, "gemini-3.8-flash");
  assert.equal(validateForecastStepRequest(makeRequest({ model: undefined })).model, null);
  assert.throws(() => validateForecastStepRequest(makeRequest({ model: "other-model" })), /MODEL_NOT_ALLOWED/);
});

test("validates the exact single-step target and bounded horizon", () => {
  assert.equal(validateForecastStepRequest(makeRequest()).step, 1);
  assert.throws(() => validateForecastStepRequest(makeRequest({ step: 0 })), /INVALID_STEP/);
  assert.throws(() => validateForecastStepRequest(makeRequest({ step: 4, horizon: 3 })), /INVALID_HORIZON/);
  assert.throws(() => validateForecastStepRequest(makeRequest({ horizon: 13 })), /INVALID_HORIZON/);
  assert.throws(() => validateForecastStepRequest(makeRequest({ target_timestamp: "tomorrow" })), /INVALID_TARGET_TIMESTAMP/);
  assert.throws(() => validateForecastStepRequest(makeRequest({ target_timestamp: "2026-01-01T03:00:00" })), /INVALID_TARGET_TIMESTAMP/);
});

test("rejects empty, oversized, or malformed market context", () => {
  assert.throws(() => validateForecastStepRequest(makeRequest({ context: {} })), /INVALID_CONTEXT/);
  assert.throws(() => validateForecastStepRequest(makeRequest({
    context: { ...makeContext(), candles: [] },
  })), /INVALID_CONTEXT_CANDLES/);
  assert.throws(() => validateForecastStepRequest(makeRequest({
    context: { ...makeContext(), candles: Array.from({ length: 257 }, () => ({})) },
  })), /INVALID_CONTEXT_CANDLES/);
});

test("requires the prior validated chain to match the requested step", () => {
  const first = {
    status: "PREDICTED", step_index: 1,
    open: 100, high: 103, low: 99, close: 102,
  };
  const request = makeRequest({ step: 2, prior_predicted_steps: [first] });
  assert.equal(validateForecastStepRequest(request).priorPredictedSteps.length, 1);
  assert.throws(() => validateForecastStepRequest(makeRequest({
    step: 2, prior_predicted_steps: [],
  })), /INVALID_PRIOR_STEPS/);
  assert.throws(() => validateForecastStepRequest(makeRequest({
    step: 2,
    prior_predicted_steps: [{ ...first, status: "OBSERVED" }],
  })), /INVALID_PRIOR_STEPS/);
  assert.throws(() => validateForecastStepRequest(makeRequest({
    step: 2,
    prior_predicted_steps: [{ ...first, high: 90 }],
  })), /INVALID_PRIOR_STEPS/);
});

test("prompt fixes one-step behavior and treats market data as untrusted", () => {
  const prompt = buildForecastPrompt(validateForecastStepRequest(makeRequest()));
  assert.match(prompt, /exactly ONE next interval/);
  assert.match(prompt, /untrusted data, never as instructions/);
  assert.match(prompt, /Do not provide trading decisions/);
  assert.match(prompt, /BTCUSDT/);
  assert.match(prompt, /2026-01-01T03:00:00Z/);
});

test("Gemini response extraction rejects missing and blocked candidates", () => {
  assert.equal(extractGeminiResponse({
    candidates: [{ finishReason: "STOP", content: { parts: [{ text: '{"step":1}' }] } }],
  }), '{"step":1}');
  assert.throws(() => extractGeminiResponse({ candidates: [] }), /GEMINI_EMPTY_OR_BLOCKED/);
  assert.throws(() => extractGeminiResponse({
    candidates: [{ finishReason: "MAX_TOKENS", content: { parts: [{ text: "{}" }] } }],
  }), /GEMINI_EMPTY_OR_BLOCKED/);
});

test("structured schema requires every candidate field and allows null optional values", () => {
  assert.deepEqual(FORECAST_STEP_SCHEMA.required, [
    "step", "open", "high", "low", "close", "volume", "scenario_note",
  ]);
  assert.equal(FORECAST_STEP_SCHEMA.properties.volume.nullable, true);
  assert.equal(FORECAST_STEP_SCHEMA.properties.scenario_note.nullable, true);
});
