const RENDER_API_URL = (process.env.RENDER_API_URL || "https://nathan-terminal-api.onrender.com").replace(/\/$/, "");
const GEMINI_MODELS = new Set(["gemini-3.6-flash", "gemini-3.5-flash-lite"]);
const DEFAULT_ANALYST_MODEL = "gemini-3.6-flash";
const DEFAULT_CHAT_MODEL = "gemini-3.5-flash-lite";

export function json(res, status, body) {
  res.status(status).setHeader("Content-Type", "application/json; charset=utf-8").send(JSON.stringify(body));
}

export function selectedModel(value, fallback) {
  return GEMINI_MODELS.has(value) ? value : fallback;
}

export async function wakeRender() {
  const response = await fetch(`${RENDER_API_URL}/ready`, { signal: AbortSignal.timeout(8000), cache: "no-store" });
  if (!response.ok) throw new Error(`Market-data service is not ready (HTTP ${response.status}). Retry in a moment.`);
  return true;
}

export async function getCandles(symbol, interval, limit, provider, authorization) {
  const url = new URL(`${RENDER_API_URL}/api/v1/markets/${encodeURIComponent(symbol)}/candles`);
  url.searchParams.set("interval", interval);
  url.searchParams.set("limit", String(limit));
  url.searchParams.set("provider", provider);
  const response = await fetch(url, {
    headers: authorization ? { authorization } : {},
    signal: AbortSignal.timeout(25000),
    cache: "no-store",
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    const error = new Error(payload.detail || `Render candle request failed (${response.status}).`);
    error.status = response.status;
    throw error;
  }
  if (!Array.isArray(payload.candles) || payload.candles.length === 0) {
    throw new Error(`Render returned no ${interval} candles for ${symbol}; Gemini analysis was not started.`);
  }
  return payload;
}

export async function generateGemini(model, contents, maxOutputTokens = 1800, options = {}) {
  const apiKey = (process.env.GEMINI_API_KEY || "").trim();
  if (!apiKey) {
    const error = new Error("Gemini is not configured on Vercel. Add GEMINI_API_KEY to the nathan-terminal Vercel project.");
    error.status = 503;
    throw error;
  }
  const body = {
    contents,
    generationConfig: {
      maxOutputTokens,
      ...(options.generationConfig || {}),
    },
  };
  if (options.systemInstruction) {
    body.systemInstruction = { parts: [{ text: options.systemInstruction }] };
  }
  const response = await fetch(`https://generativelanguage.googleapis.com/v1beta/models/${model}:generateContent`, {
    method: "POST",
    headers: { "Content-Type": "application/json", "x-goog-api-key": apiKey },
    body: JSON.stringify(body),
    signal: AbortSignal.timeout(50000),
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    const providerMessage = payload?.error?.message || "Gemini request failed.";
    const error = new Error(response.status === 429 ? "Gemini quota or rate limit reached. Try again later." : `Gemini request failed (${response.status}): ${providerMessage.slice(0, 300)}`);
    error.status = response.status === 429 ? 503 : 502;
    throw error;
  }
  const parts = payload?.candidates?.[0]?.content?.parts || [];
  const answer = parts.map((part) => part?.text || "").join("\n").trim();
  if (!answer) {
    const error = new Error("Gemini returned no response text.");
    error.status = 502;
    throw error;
  }
  return answer;
}

export { RENDER_API_URL, DEFAULT_ANALYST_MODEL, DEFAULT_CHAT_MODEL };
