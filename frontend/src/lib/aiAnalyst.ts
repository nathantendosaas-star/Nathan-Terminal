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

export async function fetchGeminiStatus(): Promise<{configured:boolean;model:string;provider:string;models:string[]}> {
  const response = await fetch(`${API_BASE}/api/v1/analysis/status`, { headers: authHeaders() });
  if (!response.ok) throw new Error(`AI Analyst status unavailable (${response.status}).`);
  return response.json();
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

export async function selectGeminiModel(model: "gemini-3.8-flash" | "gemini-3.6-flash"): Promise<string> {
  const response = await fetch(`${API_BASE}/api/v1/analysis/model`, {method:"PUT",headers:{"Content-Type":"application/json", ...authHeaders()},body:JSON.stringify({model})});
  if (!response.ok) { const body=await response.json().catch(()=>null); throw new Error(body?.detail || `Unable to change Gemini model (${response.status}).`); }
  const result=await response.json() as {model:string}; return result.model;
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
