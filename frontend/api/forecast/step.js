import { timingSafeEqual } from "node:crypto";
import {
  buildForecastPrompt,
  extractGeminiResponse,
  FORECAST_MODELS,
  FORECAST_STEP_SCHEMA,
  validateForecastStepRequest,
} from "../../server/forecast-step.js";

const MAX_REQUEST_BYTES = 96_000;
const GEMINI_TIMEOUT_MS = 45_000;

function json(response, status, payload) {
  response.statusCode = status;
  response.setHeader("Content-Type", "application/json; charset=utf-8");
  response.setHeader("Cache-Control", "no-store, max-age=0");
  response.end(JSON.stringify(payload));
}

function safeEqual(left, right) {
  if (typeof left !== "string" || typeof right !== "string" || !left || !right) return false;
  const a = Buffer.from(left);
  const b = Buffer.from(right);
  return a.length === b.length && timingSafeEqual(a, b);
}

function mapRequestError(code) {
  const badRequestCodes = new Set([
    "INVALID_REQUEST", "INVALID_CONTEXT", "INVALID_STEP", "INVALID_HORIZON",
    "INVALID_TARGET_TIMESTAMP", "MODEL_NOT_ALLOWED", "INVALID_CONTEXT_CANDLES",
    "INVALID_CONTEXT_METADATA", "CONTEXT_TOO_LARGE", "INVALID_PRIOR_STEPS",
  ]);
  return badRequestCodes.has(code) ? 400 : 502;
}

export default async function handler(request, response) {
  if (request.method !== "POST") {
    response.setHeader("Allow", "POST");
    return json(response, 405, { error: "METHOD_NOT_ALLOWED" });
  }

  const expectedToken = process.env.FORECAST_GEMINI_SERVICE_TOKEN;
  const suppliedToken = request.headers.authorization?.startsWith("Bearer ")
    ? request.headers.authorization.slice(7).trim()
    : "";
  if (!safeEqual(suppliedToken, expectedToken)) {
    return json(response, 401, { error: "UNAUTHORIZED" });
  }

  const apiKey = process.env.FORECAST_GEMINI_API_KEY?.trim();
  if (!apiKey) return json(response, 503, { error: "FORECAST_PROVIDER_NOT_CONFIGURED" });

  let body;
  try {
    body = request.body;
    if (typeof body === "string") body = JSON.parse(body);
    if (!body && request.rawBody) body = JSON.parse(request.rawBody.toString("utf8"));
    if (!body || Buffer.byteLength(JSON.stringify(body), "utf8") > MAX_REQUEST_BYTES) {
      return json(response, 413, { error: "REQUEST_TOO_LARGE" });
    }
  } catch {
    return json(response, 400, { error: "INVALID_JSON" });
  }

  let validated;
  try {
    validated = validateForecastStepRequest(body);
  } catch (error) {
    const code = typeof error?.message === "string" ? error.message : "INVALID_REQUEST";
    return json(response, mapRequestError(code), { error: code });
  }

  const configuredDefault = process.env.FORECAST_GEMINI_DEFAULT_MODEL?.trim() || "gemini-3.8-flash";
  if (!FORECAST_MODELS.includes(configuredDefault)) {
    return json(response, 503, { error: "INVALID_SERVER_MODEL_CONFIGURATION" });
  }

  const model = validated.model || configuredDefault;
  const prompt = buildForecastPrompt(validated);
  const startedAt = Date.now();
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), GEMINI_TIMEOUT_MS);

  try {
    const upstream = await fetch(
      `https://generativelanguage.googleapis.com/v1beta/models/${model}:generateContent`,
      {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "x-goog-api-key": apiKey,
        },
        body: JSON.stringify({
          contents: [{ role: "user", parts: [{ text: prompt }] }],
          generationConfig: {
            temperature: 0.1,
            maxOutputTokens: 256,
            responseMimeType: "application/json",
            responseSchema: FORECAST_STEP_SCHEMA,
          },
        }),
        signal: controller.signal,
      },
    );

    if (upstream.status === 429) return json(response, 429, { error: "GEMINI_RATE_LIMITED" });
    if (upstream.status === 401 || upstream.status === 403) {
      return json(response, 502, { error: "GEMINI_CREDENTIALS_REJECTED" });
    }
    if (!upstream.ok) return json(response, 502, { error: "GEMINI_UPSTREAM_ERROR" });

    let data;
    try {
      data = await upstream.json();
    } catch {
      return json(response, 502, { error: "GEMINI_INVALID_RESPONSE" });
    }

    let responseText;
    try {
      responseText = extractGeminiResponse(data);
    } catch {
      return json(response, 502, { error: "GEMINI_EMPTY_OR_BLOCKED" });
    }

    const usage = data.usageMetadata ?? {};
    return json(response, 200, {
      response_text: responseText,
      model,
      latency_ms: Date.now() - startedAt,
      request_id: upstream.headers.get("x-request-id") || upstream.headers.get("x-goog-request-id") || null,
      usage: {
        prompt_tokens: Number.isInteger(usage.promptTokenCount) ? usage.promptTokenCount : null,
        output_tokens: Number.isInteger(usage.candidatesTokenCount) ? usage.candidatesTokenCount : null,
        thinking_tokens: Number.isInteger(usage.thoughtsTokenCount) ? usage.thoughtsTokenCount : null,
        total_tokens: Number.isInteger(usage.totalTokenCount) ? usage.totalTokenCount : null,
      },
    });
  } catch (error) {
    if (error?.name === "AbortError") return json(response, 504, { error: "GEMINI_TIMEOUT" });
    return json(response, 502, { error: "GEMINI_UNAVAILABLE" });
  } finally {
    clearTimeout(timeout);
  }
}
