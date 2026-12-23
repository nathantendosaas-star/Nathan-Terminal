export const config = { maxDuration: 60 };

import fs from "node:fs";
import { json, selectedModel, wakeRender, getCandles, generateGemini, RENDER_API_URL, DEFAULT_ANALYST_MODEL } from "../_lib/gemini.js";
import { tokenizeCandles, reconstructForecastCandles } from "../_lib/kronos-tokenizer.js";

const PLAYBOOK = fs.readFileSync(new URL("../_lib/kronos-playbook.md", import.meta.url), "utf8");

const FORECAST_SCHEMA = {
  type: "object",
  properties: {
    regime: { type: "string" },
    up_probability: { type: "number" },
    invalidation_atr: { type: "number" },
    news_impact: { type: "string" },
    analysis: { type: "string" },
    steps: {
      type: "array",
      items: {
        type: "object",
        properties: {
          step: { type: "integer" },
          delta_close_atr: { type: "number" },
          range_atr: { type: "number" },
          upper_wick_ratio: { type: "number" },
          lower_wick_ratio: { type: "number" },
          p10_close_atr: { type: "number" },
          p90_close_atr: { type: "number" },
        },
        required: ["step", "delta_close_atr", "range_atr", "upper_wick_ratio", "lower_wick_ratio", "p10_close_atr", "p90_close_atr"],
      },
    },
  },
  required: ["regime", "up_probability", "invalidation_atr", "news_impact", "analysis", "steps"],
};

async function getNewsHeadlines(symbol, authorization) {
  const url = new URL(`${RENDER_API_URL}/api/v1/news`);
  url.searchParams.set("symbol", symbol);
  url.searchParams.set("limit", "6");
  try {
    const response = await fetch(url, { headers: authorization ? { authorization } : {}, signal: AbortSignal.timeout(8000), cache: "no-store" });
    if (!response.ok) return [];
    const payload = await response.json();
    const items = Array.isArray(payload) ? payload : (payload.items || []);
    return items.slice(0, 6).map((item) => ({
      title: item.title,
      source: item.source,
      published_at: item.published_at,
      category: item.event_category,
    }));
  } catch {
    return [];
  }
}

function buildPrompt(symbol, interval, tokenized, news, question, horizon) {
  return [
    `Instrument: ${symbol} | Timeframe: ${interval} | Forecast Horizon: ${horizon} candles`,
    `Last Close: ${tokenized.last_close} | Last Time (UTC): ${tokenized.last_time} | ATR(14): ${tokenized.atr_14} (${tokenized.atr_pct}%)`,
    `Technical Context: ${JSON.stringify(tokenized.indicators)}`,
    `Pre-Tokenized K-Line Sequence (${tokenized.lookback_count} bars, oldest -> latest):`,
    tokenized.compact_sequence.join("\n"),
    `Latest RSS News Headlines (${news.length}): ${news.length ? JSON.stringify(news) : "None available."}`,
    `User Research Question: ${question}`,
    `Generate the ${horizon}-step Kronos-style forecast in normalized ATR space.`,
  ].join("\n\n");
}

export default async function handler(req, res) {
  if (req.method !== "POST") return json(res, 405, { detail: "Method not allowed." });
  try {
    const {
      symbol,
      interval = "1h",
      provider = "binance",
      question = "Forecast the next 10 candles using Kronos K-line structure, volatility regime, and news catalysts.",
      model,
      horizon = 10,
    } = req.body || {};
    if (typeof symbol !== "string" || !symbol.trim() || symbol.length > 30) return json(res, 400, { detail: "A valid symbol is required." });
    if (!["binance", "twelvedata"].includes(provider)) return json(res, 400, { detail: "Unsupported market-data provider." });
    if (typeof question !== "string" || question.length > 1200) return json(res, 400, { detail: "Question must be 1,200 characters or fewer." });

    const stepsHorizon = Math.min(20, Math.max(3, Number(horizon) || 10));
    const authorization = req.headers.authorization || "";
    await wakeRender();
    const normalized = provider === "twelvedata" ? symbol.trim().toUpperCase() : symbol.toUpperCase().replace(/[\/-]/g, "");

    const [data, news] = await Promise.all([
      getCandles(symbol.trim(), interval, provider === "twelvedata" ? 100 : 120, provider, authorization),
      getNewsHeadlines(normalized, authorization),
    ]);

    const tokenized = tokenizeCandles(data.candles, data.technical_analysis, 60);
    const activeModel = selectedModel(model, DEFAULT_ANALYST_MODEL);
    const rawText = await generateGemini(
      activeModel,
      [{ role: "user", parts: [{ text: buildPrompt(normalized, interval, tokenized, news, question.trim(), stepsHorizon) }] }],
      2200,
      {
        systemInstruction: PLAYBOOK,
        generationConfig: {
          temperature: 0.35,
          responseMimeType: "application/json",
          responseSchema: FORECAST_SCHEMA,
        },
      },
    );

    let parsed;
    try {
      parsed = JSON.parse(rawText);
    } catch {
      throw Object.assign(new Error("Gemini returned invalid JSON for the K-line forecast."), { status: 502 });
    }

    const reconstructed = reconstructForecastCandles(parsed.steps, tokenized, interval, stepsHorizon);
    const invalidationAtr = Number(parsed.invalidation_atr);
    const invalidationPrice = Number.isFinite(invalidationAtr)
      ? Math.round((tokenized.last_close + invalidationAtr * tokenized.atr_14) * 1e6) / 1e6
      : null;

    return json(res, 200, {
      symbol: normalized,
      interval,
      source: data.source,
      model: activeModel,
      generated_at: new Date().toISOString(),
      candles_analyzed: data.candles.length,
      technical_analysis: data.technical_analysis,
      analysis: parsed.analysis || "",
      observed_tail: data.candles.slice(-40),
      forecast: {
        tokenizer_version: tokenized.version,
        horizon: reconstructed.candles.length,
        regime: parsed.regime || "UNKNOWN",
        up_probability: Math.min(1, Math.max(0, Number(parsed.up_probability) || 0.5)),
        expected_return_pct: reconstructed.expected_return_pct,
        invalidation_price: invalidationPrice,
        news_impact: parsed.news_impact || "No material news catalyst.",
        news_count: news.length,
        validation_status: reconstructed.validation_status,
        candles: reconstructed.candles,
      },
      disclaimer: "Kronos-style AI forecast and research only. Not investment advice or a guaranteed price prediction.",
    });
  } catch (error) {
    return json(res, error.status || 502, { detail: error.message || "AI Analyst request failed." });
  }
}
