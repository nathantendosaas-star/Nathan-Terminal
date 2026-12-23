const INTERVAL_SECONDS = {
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
};

function clamp(value, min, max) {
  return Math.min(max, Math.max(min, value));
}

function round(value, digits = 2) {
  const factor = 10 ** digits;
  return Math.round(value * factor) / factor;
}

function mean(values) {
  if (!values.length) return 0;
  return values.reduce((acc, v) => acc + v, 0) / values.length;
}

function std(values, avg) {
  if (values.length < 2) return 1e-6;
  const variance = values.reduce((acc, v) => acc + (v - avg) ** 2, 0) / values.length;
  return Math.max(Math.sqrt(variance), 1e-6);
}

function computeAtr14(candles) {
  if (candles.length < 2) {
    const c = candles[0];
    return Math.max((Number(c?.high) || 0) - (Number(c?.low) || 0), (Number(c?.close) || 1) * 0.005);
  }
  const trs = [];
  for (let i = 1; i < candles.length; i += 1) {
    const cur = candles[i];
    const prevClose = Number(candles[i - 1].close);
    const high = Number(cur.high);
    const low = Number(cur.low);
    trs.push(Math.max(high - low, Math.abs(high - prevClose), Math.abs(low - prevClose)));
  }
  const period = Math.min(14, trs.length);
  let atr = mean(trs.slice(0, period));
  for (let i = period; i < trs.length; i += 1) {
    atr = (atr * (period - 1) + trs[i]) / period;
  }
  const lastClose = Number(candles[candles.length - 1].close) || 1;
  return Math.max(atr, lastClose * 0.0005);
}

/**
 * Deterministic Kronos-style K-line tokenizer.
 * Converts continuous OHLCV candles into normalized coarse + fine discrete tokens
 * so Gemini only performs sequence forecasting, never raw-price arithmetic.
 */
export function tokenizeCandles(candles, technical = null, lookback = 60) {
  if (!Array.isArray(candles) || candles.length === 0) {
    throw new Error("At least one candle is required for tokenization.");
  }

  const windowCandles = candles.slice(-Math.max(lookback, 20));
  const atr14 = Number(technical?.atr_14) > 0 ? Number(technical.atr_14) : computeAtr14(windowCandles);
  const lastCandle = windowCandles[windowCandles.length - 1];
  const lastClose = Number(lastCandle.close);
  const lastTime = lastCandle.time;

  const logReturns = [];
  for (let i = 1; i < windowCandles.length; i += 1) {
    const prev = Math.max(Number(windowCandles[i - 1].close), 1e-8);
    const cur = Math.max(Number(windowCandles[i].close), 1e-8);
    logReturns.push(Math.log(cur / prev));
  }
  const retMean = mean(logReturns);
  const retStd = std(logReturns, retMean);

  const volumes = windowCandles.map((c) => Math.max(Number(c.volume) || 0, 0));
  const volSlice = volumes.slice(-20);
  const volMean = mean(volSlice);
  const volStd = std(volSlice, volMean);

  const encodedSlice = windowCandles.slice(-lookback);
  const tokens = encodedSlice.map((candle, idx) => {
    const open = Number(candle.open);
    const high = Number(candle.high);
    const low = Number(candle.low);
    const close = Number(candle.close);
    const volume = Math.max(Number(candle.volume) || 0, 0);

    const globalIdx = windowCandles.length - encodedSlice.length + idx;
    const prevClose = globalIdx > 0 ? Math.max(Number(windowCandles[globalIdx - 1].close), 1e-8) : Math.max(open, 1e-8);
    const logRet = Math.log(Math.max(close, 1e-8) / prevClose);
    const retZ = round(clamp((logRet - retMean) / retStd, -4, 4), 2);

    const range = Math.max(high - low, 1e-8);
    const rangeAtr = round(clamp(range / atr14, 0, 6), 2);
    const body = close - open;
    const bodyRatio = round(clamp(body / range, -1, 1), 2);
    const upperWick = round(clamp((high - Math.max(open, close)) / range, 0, 1), 2);
    const lowerWick = round(clamp((Math.min(open, close) - low) / range, 0, 1), 2);
    const volZ = round(clamp((volume - volMean) / volStd, -3, 5), 2);

    const dir = Math.abs(body) <= range * 0.1 ? "DOJI" : body > 0 ? "BULL" : "BEAR";
    const regime = rangeAtr >= 1.5 ? "EXP" : rangeAtr <= 0.65 ? "COMP" : "NORM";
    const offset = idx - encodedSlice.length;

    return {
      offset,
      coarse: `${dir}:${regime}`,
      ret_z: retZ,
      range_atr: rangeAtr,
      body_ratio: bodyRatio,
      upper_wick: upperWick,
      lower_wick: lowerWick,
      vol_z: volZ,
      compact: `t${offset}|${dir}|${regime}|rz:${retZ}|ra:${rangeAtr}|b:${bodyRatio}|uw:${upperWick}|lw:${lowerWick}|vz:${volZ}`,
    };
  });

  const ma = technical?.moving_averages || {};
  const ema20DistAtr = ma.ema_20 != null ? round((lastClose - Number(ma.ema_20)) / atr14, 2) : null;
  const ema50DistAtr = ma.ema_50 != null ? round((lastClose - Number(ma.ema_50)) / atr14, 2) : null;
  const supportDistAtr = technical?.support?.price != null ? round((lastClose - Number(technical.support.price)) / atr14, 2) : null;
  const resistanceDistAtr = technical?.resistance?.price != null ? round((Number(technical.resistance.price) - lastClose) / atr14, 2) : null;

  return {
    version: "kronos-tok-v1",
    lookback_count: tokens.length,
    last_close: lastClose,
    last_time: lastTime,
    atr_14: round(atr14, 6),
    atr_pct: round((atr14 / Math.max(lastClose, 1e-8)) * 100, 3),
    ret_mean: round(retMean, 6),
    ret_std: round(retStd, 6),
    indicators: {
      rsi_14: technical?.rsi_14 ?? null,
      macd_histogram: technical?.macd?.histogram ?? null,
      ema20_dist_atr: ema20DistAtr,
      ema50_dist_atr: ema50DistAtr,
      support_price: technical?.support?.price ?? null,
      support_dist_atr: supportDistAtr,
      resistance_price: technical?.resistance?.price ?? null,
      resistance_dist_atr: resistanceDistAtr,
      market_structure: technical?.market_structure ?? "unknown",
    },
    compact_sequence: tokens.map((t) => t.compact),
  };
}

/**
 * Deterministic inverse-normalization and invariant validator.
 * Converts Gemini's normalized ATR-space predictions into valid OHLC candles
 * and p10/p90 uncertainty bands.
 */
export function reconstructForecastCandles(rawSteps, tokenizerSummary, interval = "1h", horizon = 10) {
  const stepSeconds = INTERVAL_SECONDS[interval] || 3600;
  const lastClose = Number(tokenizerSummary.last_close);
  const atr = Math.max(Number(tokenizerSummary.atr_14), lastClose * 0.0005);
  const originMs = Date.parse(tokenizerSummary.last_time) || Date.now();

  const steps = Array.isArray(rawSteps) ? rawSteps.slice(0, horizon) : [];
  let prevClose = lastClose;
  let clampedCount = 0;

  const predicted = steps.map((step, index) => {
    const rawDelta = Number(step?.delta_close_atr ?? 0);
    const deltaAtr = clamp(Number.isFinite(rawDelta) ? rawDelta : 0, -2.75, 2.75);
    if (deltaAtr !== rawDelta) clampedCount += 1;

    const rawRange = Number(step?.range_atr ?? 1.0);
    const rangeAtr = clamp(Number.isFinite(rawRange) ? rawRange : 1.0, 0.2, 3.5);
    if (rangeAtr !== rawRange) clampedCount += 1;

    const upperWickRatio = clamp(Number(step?.upper_wick_ratio ?? 0.2) || 0.2, 0, 0.8);
    const lowerWickRatio = clamp(Number(step?.lower_wick_ratio ?? 0.2) || 0.2, 0, 0.8);

    const open = prevClose;
    const close = Math.max(1e-8, prevClose + deltaAtr * atr);
    const body = Math.abs(close - open);
    const totalRange = Math.max(body, rangeAtr * atr);
    const wickBudget = Math.max(0, totalRange - body);
    const wickSum = upperWickRatio + lowerWickRatio;
    const upperWick = wickSum > 0 ? wickBudget * (upperWickRatio / wickSum) : wickBudget * 0.5;
    const lowerWick = wickSum > 0 ? wickBudget * (lowerWickRatio / wickSum) : wickBudget * 0.5;

    const high = Math.max(open, close) + upperWick;
    const low = Math.max(1e-8, Math.min(open, close) - lowerWick);

    const cumOffsetAtr = (close - lastClose) / atr;
    const rawP10 = Number(step?.p10_close_atr);
    const rawP90 = Number(step?.p90_close_atr);
    const p10Atr = Number.isFinite(rawP10) ? Math.min(rawP10, cumOffsetAtr) : cumOffsetAtr - 0.8 * Math.sqrt(index + 1);
    const p90Atr = Number.isFinite(rawP90) ? Math.max(rawP90, cumOffsetAtr) : cumOffsetAtr + 0.8 * Math.sqrt(index + 1);

    const p10Price = Math.max(1e-8, lastClose + p10Atr * atr);
    const p90Price = Math.max(p10Price, lastClose + p90Atr * atr);

    prevClose = close;
    const time = new Date(originMs + (index + 1) * stepSeconds * 1000).toISOString();

    return {
      step: index + 1,
      time,
      open: round(open, 6),
      high: round(high, 6),
      low: round(low, 6),
      close: round(close, 6),
      p10: round(p10Price, 6),
      p90: round(p90Price, 6),
      delta_close_atr: round(deltaAtr, 3),
    };
  });

  const lastPred = predicted[predicted.length - 1];
  const expectedReturnPct = lastPred ? round(((lastPred.close - lastClose) / lastClose) * 100, 3) : 0;

  return {
    candles: predicted,
    validation_status: clampedCount > 0 ? "CLAMPED" : "VALIDATED",
    clamped_fields: clampedCount,
    expected_return_pct: expectedReturnPct,
  };
}
