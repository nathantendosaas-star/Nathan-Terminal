import { authHeaders } from "./auth";

import type { ForecastCandle } from "./marketData";

const API_BASE = (import.meta.env.VITE_API_BASE_URL || "").replace(/\/$/, "");

export type LlmForecastStatus =
  | "QUEUED"
  | "RUNNING"
  | "SUCCEEDED"
  | "PARTIAL"
  | "FAILED"
  | "CANCELLED"
  | "EXPIRED";

export type LlmForecastServiceStatus = {
  enabled: boolean;
  engine: "gemini_sequential";
  experimental: true;
  model: string;
  allowed_symbols: string[];
  allowed_providers: string[];
  allowed_timeframes: string[];
  limits: {
    max_horizon: number;
    max_concurrent_jobs: number;
    job_ttl_seconds: number;
  };
};

export type LlmForecastJob = {
  job_id: string;
  status: LlmForecastStatus;
  symbol: string;
  provider: string;
  timeframe: string;
  forecast_origin: string;
  horizon: number;
  completed_steps: number;
  model_alias: string;
  model_version: string;
  prompt_version: string;
  schema_version: string;
  feature_version: string;
  snapshot_hash: string;
  retry_count: number;
  total_tokens: number;
  estimated_cost_usd: number;
  error_code: string | null;
  terminal_reason: string | null;
  cancel_requested: boolean;
  expires_at: string;
  created_at: string;
  started_at: string | null;
  updated_at: string;
  completed_at: string | null;
  experimental: true;
};

export type LlmPredictedCandle = ForecastCandle & {
  status: "PREDICTED";
  step_index: number;
  scenario_note?: string | null;
  validation_status: string;
  latency_ms: number;
};

export type LlmForecastResult = {
  job: LlmForecastJob;
  predicted_candles: LlmPredictedCandle[];
  experimental: true;
  disclaimer: string;
};

export const TERMINAL_LLM_JOB_STATUSES: ReadonlySet<LlmForecastStatus> = new Set([
  "SUCCEEDED",
  "PARTIAL",
  "FAILED",
  "CANCELLED",
  "EXPIRED",
]);

export function isTerminalLlmJobStatus(status: LlmForecastStatus): boolean {
  return TERMINAL_LLM_JOB_STATUSES.has(status);
}

export function nextLlmPollDelayMs(attempt: number): number {
  const schedule = [2000, 3000, 5000, 8000];
  return schedule[Math.min(Math.max(0, attempt), schedule.length - 1)];
}

export function createIdempotencyKey(symbol: string, timeframe: string): string {
  const randomPart =
    typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
      ? crypto.randomUUID()
      : `${Date.now()}-${Math.random().toString(16).slice(2)}`;
  return `llm-${symbol}-${timeframe}-${randomPart}`;
}

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...authHeaders(),
      ...(init?.headers ?? {}),
    },
  });
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    throw new Error(body?.detail || `Forecast API request failed (${response.status}).`);
  }
  return response.json() as Promise<T>;
}

export function fetchLlmForecastStatus(): Promise<LlmForecastServiceStatus> {
  return requestJson<LlmForecastServiceStatus>("/api/v1/forecasts/llm/status");
}

export function createLlmForecastJob(params: {
  symbol: string;
  provider: "binance" | "twelvedata";
  timeframe: string;
  horizon: number;
  idempotency_key: string;
}): Promise<{ created: boolean; job: LlmForecastJob }> {
  return requestJson<{ created: boolean; job: LlmForecastJob }>("/api/v1/forecasts/llm/jobs", {
    method: "POST",
    body: JSON.stringify(params),
  });
}

export function fetchLatestLlmForecastJob(): Promise<{ job: LlmForecastJob | null }> {
  return requestJson<{ job: LlmForecastJob | null }>("/api/v1/forecasts/llm/jobs/latest");
}

export function fetchLlmForecastJob(jobId: string): Promise<{ job: LlmForecastJob }> {
  return requestJson<{ job: LlmForecastJob }>(`/api/v1/forecasts/llm/jobs/${encodeURIComponent(jobId)}`);
}

export function fetchLlmForecastResult(jobId: string): Promise<LlmForecastResult> {
  return requestJson<LlmForecastResult>(`/api/v1/forecasts/llm/jobs/${encodeURIComponent(jobId)}/result`);
}

export function cancelLlmForecastJob(jobId: string): Promise<{ job: LlmForecastJob }> {
  return requestJson<{ job: LlmForecastJob }>(`/api/v1/forecasts/llm/jobs/${encodeURIComponent(jobId)}/cancel`, {
    method: "POST",
  });
}
