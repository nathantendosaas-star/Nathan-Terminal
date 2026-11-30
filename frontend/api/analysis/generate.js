import { timingSafeEqual } from "node:crypto";
import {
  extractGeminiText,
  validateGeminiGenerateRequest,
} from "../../server/gemini-gateway.js";

const MAX_REQUEST_BYTES = 96_000;
const TIMEOUT_MS = 45_000;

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

export default async function handler(request, response) {
  if (request.method !== "POST") {
    response.setHeader("Allow", "POST");
    return json(response, 405, { error: "METHOD_NOT_ALLOWED" });
  }

  const expectedToken = process.env.FORECAST_GEMINI_SERVICE_TOKEN;
  const suppliedToken = request.headers.authorization?.startsWith("Bearer ")
    ? request.headers.authorization.slice(7).trim()
    : "";
  if (!safeEqual(suppliedToken, expectedToken)) return json(response, 401, { error: "UNAUTHORIZED" });

  const apiKey = process.env.FORECAST_GEMINI_API_KEY?.trim();
  if (!apiKey) return json(response, 503, { error: "GEMINI_PROVIDER_NOT_CONFIGURED" });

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
    validated = validateGeminiGenerateRequest(body);
  } catch (error) {
    return json(response, error?.message === "REQUEST_TOO_LARGE" ? 413 : 400, {
      error: typeof error?.message === "string" ? error.message : "INVALID_REQUEST",
    });
  }

  const startedAt = Date.now();
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), TIMEOUT_MS);
  try {
    const upstream = await fetch(
      `https://generativelanguage.googleapis.com/v1beta/models/${validated.model}:generateContent`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json", "x-goog-api-key": apiKey },
        body: JSON.stringify({
          ...(validated.systemInstruction ? { systemInstruction: validated.systemInstruction } : {}),
          contents: validated.contents,
          generationConfig: validated.generationConfig,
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
    try { data = await upstream.json(); } catch { return json(response, 502, { error: "GEMINI_INVALID_RESPONSE" }); }
    let answer;
    try { answer = extractGeminiText(data); } catch { return json(response, 502, { error: "GEMINI_EMPTY_OR_BLOCKED" }); }
    const usage = data.usageMetadata ?? {};
    return json(response, 200, {
      answer,
      model: validated.model,
      latency_ms: Date.now() - startedAt,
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
