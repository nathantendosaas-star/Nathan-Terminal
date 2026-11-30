export const GEMINI_GATEWAY_MODELS = Object.freeze([
  "gemini-3.8-flash",
  "gemini-3.6-flash",
]);

const MAX_CONTENTS = 25;
const MAX_TEXT_LENGTH = 20_000;
const MAX_TOTAL_BYTES = 64_000;

export function validateGeminiGenerateRequest(body) {
  if (!body || typeof body !== "object" || Array.isArray(body)) throw new Error("INVALID_REQUEST");
  if (!GEMINI_GATEWAY_MODELS.includes(body.model)) throw new Error("MODEL_NOT_ALLOWED");
  if (!Array.isArray(body.contents) || body.contents.length < 1 || body.contents.length > MAX_CONTENTS) {
    throw new Error("INVALID_CONTENTS");
  }
  const contents = body.contents.map((item) => {
    if (!item || typeof item !== "object" || !["user", "model"].includes(item.role) ||
        typeof item.text !== "string" || !item.text.trim() || item.text.length > MAX_TEXT_LENGTH) {
      throw new Error("INVALID_CONTENTS");
    }
    return { role: item.role, parts: [{ text: item.text }] };
  });
  const systemInstruction = body.system_instruction ?? "";
  if (typeof systemInstruction !== "string" || systemInstruction.length > 8_000) {
    throw new Error("INVALID_SYSTEM_INSTRUCTION");
  }
  const config = body.generation_config ?? {};
  const temperature = config.temperature ?? 0.35;
  const maxOutputTokens = config.max_output_tokens ?? 1800;
  if (typeof temperature !== "number" || !Number.isFinite(temperature) || temperature < 0 || temperature > 2 ||
      !Number.isInteger(maxOutputTokens) || maxOutputTokens < 1 || maxOutputTokens > 4096) {
    throw new Error("INVALID_GENERATION_CONFIG");
  }
  const bytes = Buffer.byteLength(JSON.stringify(body), "utf8");
  if (bytes > MAX_TOTAL_BYTES) throw new Error("REQUEST_TOO_LARGE");
  return {
    model: body.model,
    contents,
    systemInstruction: systemInstruction ? { parts: [{ text: systemInstruction }] } : undefined,
    generationConfig: { temperature, maxOutputTokens },
  };
}

export function extractGeminiText(data) {
  const candidate = data?.candidates?.[0];
  if (!candidate || ["MAX_TOKENS", "SAFETY", "RECITATION"].includes(candidate.finishReason)) {
    throw new Error("GEMINI_EMPTY_OR_BLOCKED");
  }
  const parts = candidate.content?.parts ?? [];
  const text = parts.filter((part) => typeof part?.text === "string").map((part) => part.text).join("").trim();
  if (!text) throw new Error("GEMINI_EMPTY_OR_BLOCKED");
  return text;
}
