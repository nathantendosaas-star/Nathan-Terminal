# Nathan Terminal Frontend

React/Vite PWA. The Vercel project root is this `frontend/` directory.

## Private Gemini forecast function

The M3 single-step forecasting endpoint is a Vercel Function at:

`POST /api/forecast/step`

It is a private service-to-service endpoint. The browser must not call it.
The Render FastAPI forecasting service calls it using a bearer token. The
Google Gemini API key exists only in Vercel server-side environment variables.

Configure these Vercel environment variables for Preview and Production:

- `FORECAST_GEMINI_API_KEY`: Google Gemini API key.
- `FORECAST_GEMINI_SERVICE_TOKEN`: high-entropy shared secret used only by Render.
- `FORECAST_GEMINI_DEFAULT_MODEL`: `gemini-3.8-flash` (or `gemini-3.6-flash`).

Configure these Render environment variables:

- `FORECAST_GEMINI_FUNCTION_URL`: `https://nathan-terminal.vercel.app/api/forecast/step`.
- `FORECAST_GEMINI_SERVICE_TOKEN`: the same high-entropy token configured in Vercel.
- `FORECAST_GEMINI_MODEL`: `gemini-3.8-flash` or `gemini-3.6-flash`.
- `FORECAST_GEMINI_ENABLED`: keep `false` until the real provider smoke test is explicitly approved.
- `FORECAST_GEMINI_TIMEOUT_SECONDS`: default `50`.

Do not remove or rename the existing Render `GEMINI_API_KEY` used by the
separate Gemini AI Analyst. M3 does not migrate or change that feature.

The Vercel function accepts only bounded market context, a target step and
one allowlisted model. Its prompt and JSON response schema are server-owned.
It returns the raw structured response text and usage/latency metadata to
Render; Python's existing response decoder and validator remain authoritative.

Vercel Hobby functions are configured with a 60-second maximum duration;
the Gemini upstream request is bounded to 45 seconds. No multi-step loop runs
inside the Vercel function. Render remains responsible for future sequential
orchestration and persistence.
