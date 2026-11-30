import { authHeaders } from "./auth";
export type GeminiAnalysisResponse = {
  symbol: string;
  interval: string;
  source: string;
  model: string;
  generated_at: string;
  candles_analyzed: number;
  technical_analysis: unknown;
  analysis: string;
  disclaimer: string;
};

const API_BASE = (import.meta.env.VITE_API_BASE_URL || "").replace(/\/$/, "");

export type GeminiModel = "gemini-3.6-flash" | "gemini-3.5-flash-lite";
export type GeminiModelPreferences = { configured: boolean; ai_analyst_model: GeminiModel; market_chat_model: GeminiModel; models: GeminiModel[] };

export async function fetchGeminiStatus(): Promise<GeminiModelPreferences> {
  const [analystResponse, chatResponse] = await Promise.all([
    fetch(`${API_BASE}/api/v1/analysis/status`, { headers: authHeaders() }),
    fetch(`${API_BASE}/api/v1/analysis/chat/status`, { headers: authHeaders() }),
  ]);
  if (!analystResponse.ok || !chatResponse.ok) throw new Error("Gemini model preferences unavailable.");
  const [analyst, chat] = await Promise.all([analystResponse.json(), chatResponse.json()]);
  return { configured: Boolean(analyst.configured && chat.configured), ai_analyst_model: analyst.ai_analyst_model || analyst.model, market_chat_model: chat.market_chat_model || chat.model, models: analyst.models };
}

export async function requestGeminiAnalysis(
  symbol: string,
  interval: string,
  provider: "binance" | "twelvedata",
  question: string,
): Promise<GeminiAnalysisResponse> {
  const response = await fetch(`${API_BASE}/api/v1/analysis`, {
    method: "POST",
    headers: {"Content-Type":"application/json", ...authHeaders()},
    body: JSON.stringify({symbol, interval, provider, question}),
  });
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    throw new Error(body?.detail || `Gemini analysis failed (${response.status}).`);
  }
  return response.json() as Promise<GeminiAnalysisResponse>;
}

export async function selectGeminiModel(model: GeminiModel): Promise<GeminiModel> {
  const response = await fetch(`${API_BASE}/api/v1/analysis/model`, {method:"PUT",headers:{"Content-Type":"application/json", ...authHeaders()},body:JSON.stringify({model})});
  if (!response.ok) { const body=await response.json().catch(() => null); throw new Error(body?.detail || `Unable to change AI Analyst model (${response.status}).`); }
  const result=await response.json() as {model:GeminiModel}; return result.model;
}

export async function selectMarketChatModel(model: GeminiModel): Promise<GeminiModel> {
  const response = await fetch(`${API_BASE}/api/v1/analysis/chat/model`, {method:"PUT",headers:{"Content-Type":"application/json", ...authHeaders()},body:JSON.stringify({model})});
  if (!response.ok) { const body=await response.json().catch(() => null); throw new Error(body?.detail || `Unable to change Market Chat model (${response.status}).`); }
  const result=await response.json() as {model:GeminiModel}; return result.model;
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

export async function sendMarketChatMessage(
  symbol: string,
  provider: "binance" | "twelvedata",
  interval: string,
  message: string,
  history: MarketChatMessage[],
): Promise<MarketChatResponse> {
  const response = await fetch(`${API_BASE}/api/v1/analysis/chat`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...authHeaders() },
    body: JSON.stringify({ symbol, provider, interval, message, history: history.slice(-12) }),
  });
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    throw new Error(body?.detail || `Gemini market chat failed (${response.status}).`);
  }
  return response.json() as Promise<MarketChatResponse>;
}
