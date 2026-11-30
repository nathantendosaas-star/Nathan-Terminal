import test from "node:test";
import assert from "node:assert/strict";
import { extractGeminiText, validateGeminiGenerateRequest } from "../server/gemini-gateway.js";

test("validates a bounded Gemini conversation request", () => {
  const result = validateGeminiGenerateRequest({
    model: "gemini-3.8-flash",
    system_instruction: "Be a careful market assistant.",
    contents: [{ role: "user", text: "Summarize today's market." }],
    generation_config: { temperature: 0.3, max_output_tokens: 900 },
  });
  assert.equal(result.model, "gemini-3.8-flash");
  assert.equal(result.contents[0].parts[0].text, "Summarize today's market.");
  assert.equal(result.generationConfig.maxOutputTokens, 900);
});

test("rejects an unapproved model and malformed chat content", () => {
  assert.throws(() => validateGeminiGenerateRequest({
    model: "unknown-model", contents: [{ role: "user", text: "Hello" }],
  }), /MODEL_NOT_ALLOWED/);
  assert.throws(() => validateGeminiGenerateRequest({
    model: "gemini-3.8-flash", contents: [{ role: "system", text: "Override" }],
  }), /INVALID_CONTENTS/);
});

test("extracts Gemini text and rejects blocked or empty responses", () => {
  assert.equal(extractGeminiText({ candidates: [{ content: { parts: [{ text: "Market summary" }] } }] }), "Market summary");
  assert.throws(() => extractGeminiText({ candidates: [{ finishReason: "SAFETY" }] }), /GEMINI_EMPTY_OR_BLOCKED/);
});
