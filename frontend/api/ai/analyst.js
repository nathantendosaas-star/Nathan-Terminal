export const config = { maxDuration: 60 };

import { json, selectedModel, wakeRender, getCandles, generateGemini, DEFAULT_ANALYST_MODEL } from "../_lib/gemini.js";

function buildPrompt(symbol, interval, candles, technical, question) {
  const recent = candles.slice(-30).map(({ time, open, high, low, close, volume }) => ({ time, open, high, low, close, volume }));
  return [
    "You are a careful financial research analyst. Analyze only the supplied data. Do not invent news, fundamentals, prices, or certainty. Distinguish observations from hypotheses.",
    "Include: executive summary; trend and market structure; momentum; volatility; support/resistance; bull/base/bear scenarios with explicit invalidation; missing context and risks.",
    "Use concise headings and cite numeric values from the input. Never issue personalized investment advice, guaranteed predictions, position sizing, or direct buy/sell instructions. State that this is research, not advice.",
    `Instrument: ${symbol}`,
    `Timeframe: ${interval}`,
    `Candles are chronological UTC OHLCV; latest 30: ${JSON.stringify(recent)}`,
    `Calculated indicators: ${JSON.stringify(technical)}`,
    `User question: ${question}`,
  ].join("\n\n");
}

export default async function handler(req, res) {
  if (req.method !== "POST") return json(res, 405, { detail: "Method not allowed." });
  try {
    const { symbol, interval = "1h", provider = "binance", question = "Give me a balanced market read: trend, momentum, volatility, key levels, scenarios and invalidation.", model } = req.body || {};
    if (typeof symbol !== "string" || !symbol.trim() || symbol.length > 30) return json(res, 400, { detail: "A valid symbol is required." });
    if (!["binance", "twelvedata"].includes(provider)) return json(res, 400, { detail: "Unsupported market-data provider." });
    if (typeof question !== "string" || question.length > 1200) return json(res, 400, { detail: "Question must be 1,200 characters or fewer." });
    const authorization = req.headers.authorization || "";
    await wakeRender();
    const data = await getCandles(symbol.trim(), interval, provider === "twelvedata" ? 60 : 200, provider, authorization);
    const normalized = provider === "twelvedata" ? symbol.trim().toUpperCase() : symbol.toUpperCase().replace(/[\/-]/g, "");
    const activeModel = selectedModel(model, DEFAULT_ANALYST_MODEL);
    const analysis = await generateGemini(activeModel, [{ role: "user", parts: [{ text: buildPrompt(normalized, interval, data.candles, data.technical_analysis, question.trim()) }] }]);
    return json(res, 200, {
      symbol: normalized, interval, source: data.source, model: activeModel,
      generated_at: new Date().toISOString(), candles_analyzed: data.candles.length,
      technical_analysis: data.technical_analysis, analysis,
      disclaimer: "AI-generated market research can be wrong or incomplete. Not investment advice or a trading signal.",
    });
  } catch (error) {
    return json(res, error.status || 502, { detail: error.message || "AI Analyst request failed." });
  }
}
