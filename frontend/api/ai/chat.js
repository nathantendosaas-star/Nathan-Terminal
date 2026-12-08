export const config = { maxDuration: 60 };

import { json, selectedModel, wakeRender, getCandles, generateGemini, RENDER_API_URL, DEFAULT_CHAT_MODEL } from "../_lib/gemini.js";

async function getNews(symbol, authorization) {
  const url = new URL(`${RENDER_API_URL}/api/v1/news`);
  url.searchParams.set("q", symbol);
  url.searchParams.set("limit", "8");
  try {
    const response = await fetch(url, { headers: authorization ? { authorization } : {}, signal: AbortSignal.timeout(12000), cache: "no-store" });
    if (!response.ok) return { items: [], fetchedAt: null };
    const payload = await response.json();
    const items = Array.isArray(payload) ? payload : (payload.items || payload.articles || payload.news || []);
    return { items: items.slice(0, 8), fetchedAt: new Date().toISOString() };
  } catch { return { items: [], fetchedAt: null }; }
}

export default async function handler(req, res) {
  if (req.method !== "POST") return json(res, 405, { detail: "Method not allowed." });
  try {
    const { symbol, provider = "binance", interval = "1h", message, history = [], model } = req.body || {};
    if (typeof symbol !== "string" || !symbol.trim() || symbol.length > 30) return json(res, 400, { detail: "A valid symbol is required." });
    if (!["binance", "twelvedata"].includes(provider)) return json(res, 400, { detail: "Unsupported market-data provider." });
    if (typeof message !== "string" || !message.trim() || message.length > 2000) return json(res, 400, { detail: "Message must be between 1 and 2,000 characters." });
    if (!Array.isArray(history) || history.length > 12) return json(res, 400, { detail: "Chat history is limited to 12 messages." });
    const authorization = req.headers.authorization || "";
    await wakeRender();
    const normalized = provider === "twelvedata" ? symbol.trim().toUpperCase() : symbol.toUpperCase().replace(/[\/-]/g, "");
    const [intraday, daily, news] = await Promise.all([
      getCandles(symbol, interval, 72, provider, authorization),
      getCandles(symbol, "1d", 7, provider, authorization).catch(() => null),
      getNews(normalized, authorization),
    ]);
    const dailyCandles = daily?.candles || [];
    const context = {
      instrument: normalized, requested_interval: interval, preferred_provider: provider,
      intraday_candles: intraday.candles.slice(-72), intraday_technical_analysis: intraday.technical_analysis,
      daily_candles: dailyCandles, daily_technical_analysis: daily?.technical_analysis || null,
      latest_price: intraday.candles.at(-1)?.close ?? null,
      latest_price_time_utc: intraday.candles.at(-1)?.time ?? null,
      news: news.items,
      note: "Candles are OHLCV closes, not tick-by-tick live quotes. Do not claim unavailable context.",
    };
    const transcript = history.slice(-12)
      .filter((item) => item && ["user", "model"].includes(item.role) && typeof item.content === "string")
      .map((item) => `${item.role === "user" ? "USER" : "ASSISTANT"}: ${item.content.slice(0, 4000)}`)
      .join("\\n");
    const contents = [{
      role: "user",
      parts: [{ text: `You are Nathan Terminal's careful market research assistant. Use only the supplied market context and conversation. Do not invent live prices, events, news, fundamentals, or certainty. Clearly distinguish observed data from hypotheses. Do not give personalized financial advice or direct buy/sell orders. Explain uncertainty and cite relevant candle timestamps.\\n\\nMARKET CONTEXT:\\n${JSON.stringify(context)}\\n\\nRECENT CONVERSATION:\\n${transcript || "No earlier messages."}\\n\\nUSER'S CURRENT QUESTION:\\n${message.trim()}` }],
    }];
    const activeModel = selectedModel(model, DEFAULT_CHAT_MODEL);
    const answer = await generateGemini(activeModel, contents);
    return json(res, 200, {
      symbol: normalized, provider: intraday.source === "binance_spot" ? "Binance Spot" : "Twelve Data",
      model: activeModel, generated_at: new Date().toISOString(),
      market_data_as_of: intraday.candles.at(-1)?.time || new Date().toISOString(),
      market_data_available: intraday.candles.length > 0, market_data_warnings: daily ? [] : ["Daily candle context was unavailable."],
      news_fetched_at: news.fetchedAt, news_available: news.items.length > 0, answer,
      disclaimer: "AI-generated market research can be wrong or incomplete. Not investment advice or a trading signal.",
    });
  } catch (error) {
    return json(res, error.status || 502, { detail: error.message || "Market Chat request failed." });
  }
}
