import { json } from "../_lib/gemini.js";
export default function handler(req, res) {
  if (req.method !== "GET") return json(res, 405, { detail: "Method not allowed." });
  return json(res, 200, { configured: Boolean((process.env.GEMINI_API_KEY || "").trim()), provider: "Google Gemini API", models: ["gemini-3.6-flash", "gemini-3.5-flash-lite"] });
}
