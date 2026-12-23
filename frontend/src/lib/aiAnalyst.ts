import { authHeaders } from "./auth";

export type ForecastCandle = {
  step: number;
  time: string;
  open: number;
  high: number;
  low: number;
  close: number;
  p10: number;
  p90: number;
  delta_close_atr: number;
};

export type KronosForecast = {
  tokenizer_version: string;
  horizon: number;
  regime: string;
  up_probability: number;
  expected_return_pct: number;
  invalidation_price: number | null;
  news_impact: string;
  news_count: number;
  validation_status: string;
  candles: ForecastCandle[];
};

export type ObservedCandle = {
  time: string;
  open: number;
  high: number;
  low: number;
  close: number;
  volume?: number;
};

export type GeminiAnalysisResponse = {
  symbol: string;
  interval: string;
  source: string;
  model: string;
  generated_at: string;
  candles_analyzed: number;
  technical_analysis: unknown;
  analysis: string;
  observed_tail?: ObservedCandle[];
  forecast?: KronosForecast;
  disclaimer: string;
};

const API_BASE = (import.meta.env.VITE_API_BASE_URL || "").replace(/\/$/, "");
// Production AI endpoints are Vercel Functions on the same origin; local Vite dev routes to FastAPI.
const IS_DEV = import.meta.env.DEV;
const STATUS_URL = IS_DEV ? `${API_BASE}/api/v1/analysis/status` : "/api/ai/status";
const ANALYST_URL = IS_DEV ? `${API_BASE}/api/v1/analysis` : "/api/ai/analyst";
const CHAT_URL = IS_DEV ? `${API_BASE}/api/v1/analysis/chat` : "/api/ai/chat";

export type GeminiModel = "gemini-3.6-flash" | "gemini-3.5-flash-lite";
export type GeminiModelPreferences = { configured: boolean; ai_analyst_model: GeminiModel; market_chat_model: GeminiModel; models: GeminiModel[] };
const MODEL_OPTIONS: GeminiModel[] = ["gemini-3.6-flash", "gemini-3.5-flash-lite"];
const ANALYST_MODEL_KEY = "nathan-terminal.ai-analyst-model";
const CHAT_MODEL_KEY = "nathan-terminal.market-chat-model";
const DEFAULT_ANALYST_MODEL: GeminiModel = "gemini-3.6-flash";
const DEFAULT_CHAT_MODEL: GeminiModel = "gemini-3.5-flash-lite";

function storedModel(key: string, fallback: GeminiModel): GeminiModel {
  try {
    const value = localStorage.getItem(key);
    return MODEL_OPTIONS.includes(value as GeminiModel) ? value as GeminiModel : fallback;
  } catch { return fallback; }
}

async function waitForRenderReady(): Promise<void> {
  const deadline = Date.now() + 120_000;
  let lastError = "Render market-data service is starting.";
  while (Date.now() < deadline) {
    const controller = new AbortController();
    const timeout = window.setTimeout(() => controller.abort(), 7000);
    try {
      const response = await fetch(`${API_BASE}/ready`, { headers: authHeaders(), cache: "no-store", signal: controller.signal });
      if (response.ok) return;
      lastError = response.status === 503 ? "Render is awake but its database is still starting." : `Render readiness check returned HTTP ${response.status}.`;
    } catch {
      lastError = "Waking the Render market-data service…";
    } finally {
      window.clearTimeout(timeout);
    }
    await new Promise(resolve => window.setTimeout(resolve, 2500));
  }
  throw new Error(`${lastError} The market-data service did not become ready within 2 minutes. Please retry.`);
}

async function readError(response: Response, fallback: string): Promise<never> {
  const body = await response.json().catch(() => null);
  throw new Error(body?.detail || `${fallback} (${response.status}).`);
}

export async function fetchGeminiStatus(): Promise<GeminiModelPreferences> {
  const response = await fetch(STATUS_URL, { headers: authHeaders(), cache: "no-store" });
  if (!response.ok) await readError(response, "Gemini status unavailable");
  const status = await response.json() as { configured: boolean };
  return {
    configured: Boolean(status.configured),
    ai_analyst_model: storedModel(ANALYST_MODEL_KEY, DEFAULT_ANALYST_MODEL),
    market_chat_model: storedModel(CHAT_MODEL_KEY, DEFAULT_CHAT_MODEL),
    models: MODEL_OPTIONS,
  };
}

export async function requestGeminiAnalysis(
  symbol: string,
  interval: string,
  provider: "binance" | "twelvedata",
  question: string,
  model: GeminiModel = DEFAULT_ANALYST_MODEL,
  horizon = 10,
): Promise<GeminiAnalysisResponse> {
  await waitForRenderReady();
  const response = await fetch(ANALYST_URL, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...authHeaders() },
    body: JSON.stringify({ symbol, interval, provider, question, model, horizon }),
  });
  if (!response.ok) await readError(response, "Gemini analysis failed");
  return response.json() as Promise<GeminiAnalysisResponse>;
}

async function saveModel(key: string, model: GeminiModel): Promise<GeminiModel> {
  try { localStorage.setItem(key, model); } catch { /* Selection still applies for this request. */ }
  return model;
}

export function selectGeminiModel(model: GeminiModel): Promise<GeminiModel> {
  return saveModel(ANALYST_MODEL_KEY, model);
}
export function selectMarketChatModel(model: GeminiModel): Promise<GeminiModel> {
  return saveModel(CHAT_MODEL_KEY, model);
}

export type MarketChatMessage = { role: "user" | "model"; content: string };
export type MarketChatResponse = {
  symbol: string;
  provider: string;
  model: string;
  generated_at: string;
  market_data_as_of: string;
  market_data_available?: boolean;
  market_data_warnings?: string[];
  news_fetched_at: string | null;
  news_available: boolean;
  answer: string;
  disclaimer: string;
};

export async function sendMarketChatMessage(symbol: string, provider: "binance" | "twelvedata", interval: string, message: string, history: MarketChatMessage[], model: GeminiModel = DEFAULT_CHAT_MODEL): Promise<MarketChatResponse> {
  await waitForRenderReady();
  const response = await fetch(CHAT_URL, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...authHeaders() },
    body: JSON.stringify({ symbol, provider, interval, message, history: history.slice(-12), model }),
  });
  if (!response.ok) await readError(response, "Gemini market chat failed");
  return response.json() as Promise<MarketChatResponse>;
}
